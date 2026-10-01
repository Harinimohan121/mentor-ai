import { useEffect, useRef, useState } from "react";
import {
  MentorApiError,
  correlationId,
  submitAssessment,
} from "./api/mentorApi";
import type {
  AdaptationOutcome,
  LearningSession,
  OptionId,
} from "./api/types";
import { AppShell, ErrorState } from "./components/AppShell";
import { AdaptationView } from "./components/AdaptationView";
import { AssessmentResultView } from "./components/AssessmentResultView";
import { AssessmentView } from "./components/AssessmentView";
import { AuthScreen, AuthUnconfigured } from "./components/AuthScreen";
import type { AuthMode } from "./components/AuthScreen";
import { ConceptExplanationView } from "./components/ConceptExplanationView";
import { DemoDetails } from "./components/DemoDetails";
import { Landing } from "./components/Landing";
import { LearningInput } from "./components/LearningInput";
import { LearningJourney } from "./components/LearningJourney";
import { LearningLoading } from "./components/LearningLoading";
import { LearningModeChoice } from "./components/LearningModeChoice";
import type { LearningMode } from "./components/LearningModeChoice";
import { LessonModeBar } from "./components/LessonModeBar";
import { ProfileView } from "./components/ProfileView";
import { LearningPlanView } from "./components/LearningPlanView";
import { MentorUnderstands } from "./components/MentorUnderstands";
import { NextLessonView } from "./components/NextLessonView";
import { VideoLessonView } from "./components/VideoLessonView";
import { useLessonVideo } from "./components/useLessonVideo";
import { VisualExplanationView } from "./components/VisualExplanationView";
import { describeLearnFailure, isCancellation } from "./lib/failures";
import type { FailureView } from "./lib/failures";
import { prepareLesson } from "./lib/learningJob";
import type { LessonProgress } from "./lib/learningJob";
import {
  LEARN_TIMEOUT_MS,
  backToLessonOptions,
  showsHome,
} from "./lib/navigation";
import type { Phase } from "./lib/navigation";
import { nextLessonView } from "./lib/nextLesson";
import { displayName, phaseFor, userId } from "./lib/session";
import { RequestGate, guarded } from "./lib/requests";
import { buildAnswers } from "./lib/submission";
import type { Session } from "./lib/supabase";
import {
  currentSession,
  isConfigured,
  onAuthChange,
  signOut,
} from "./lib/supabase";

/**
 * Session state only.
 *
 * Two different senses of "session" meet in this file and are kept
 * apart. The authentication session belongs to Supabase, which stores
 * it, refreshes it and says when it changes; all this component does is
 * ask whether there is one. The learning session — here called `lesson`
 * — is a response from Mentor's API, held so it can be rendered and
 * handed back on submit.
 *
 * Deliberately absent: mastery, misconceptions, learner history,
 * marking, adaptation logic, and any notion of who the learner is
 * beyond what Supabase says. Those live in the backend, and a second
 * copy here would be a copy that drifts. What the browser genuinely
 * owns is three things — which explanation is on screen, which options
 * have been ticked, and how a failed request should be offered back.
 *
 * The flow:
 *   landing -> sign in -> input -> loading (a job, polled) -> understand
 *   -> choose text | video -> Back returns to the choice
 *
 * Profile opens over whatever is on screen and Back returns to it; Home
 * from anywhere is the question box. In full, the older description:
 *   sign in -> input -> loading -> understand -> learn (text | visual)
 *   -> submit -> review -> adaptation -> next lesson (generated,
 *   not_required or unavailable)
 *
 * Why a failed submission is treated carefully: the backend commits the
 * learner's attempt before building whatever comes next, so a request
 * can fail with the evidence already recorded. Resubmitting the same
 * assessment handle is safe — the backend replays the first outcome
 * rather than counting a second attempt — but it is offered once, on a
 * button, and never sent automatically.
 */


/** How a failed /learn/respond should be offered back to the learner. */
interface SubmitFailure {
  message: string;
  /** What, if anything, the learner can do about it. */
  action: "retry" | "restart" | "none";
}

export default function App() {
  // Supabase owns the session; this only mirrors it. `checked` is what
  // separates "nobody is signed in" from "we have not looked yet", and
  // without it a refresh flashes the login screen at somebody who is
  // perfectly well signed in.
  const [session, setSession] = useState<Session | null>(null);
  const [checked, setChecked] = useState(false);

  // The landing page comes first on every visit, signed in or not. It
  // is a screen, not a phase of a lesson: leaving it changes nothing
  // else, and the wordmark brings it back.
  const [landing, setLanding] = useState(true);
  const [authMode, setAuthMode] = useState<AuthMode>("sign-in");

  const [phase, setPhase] = useState<Phase>("input");
  // What the backend last said about the lesson being prepared. Only
  // ever set from a poll of the real job, never from a timer.
  const [progress, setProgress] = useState<LessonProgress | null>(null);
  // The profile opens over whatever is on screen rather than replacing
  // it, so Back from the profile returns to exactly that — a lesson in
  // progress, or one still being prepared, carries on underneath.
  const [profileOpen, setProfileOpen] = useState(false);
  const [hasLearnedBefore, setHasLearnedBefore] = useState(false);

  const [request, setRequest] = useState("");
  const [lesson, setLesson] = useState<LearningSession | null>(null);

  // Null until the learner picks — that is what makes it their choice.
  const [mode, setMode] = useState<LearningMode | null>(null);
  // The view the learner came Back from, so the choice can say so.
  const [lastMode, setLastMode] = useState<LearningMode | null>(null);

  // Visual mode plays the rendered video by default. A learner can drop
  // to the interactive frames — same lesson, stepped by hand — and a
  // failed render sends them there. Tracked separately for the two
  // lessons, so falling back on the first does not pre-empt the second.
  const [interactiveLesson, setInteractiveLesson] = useState(false);
  const [interactiveNext, setInteractiveNext] = useState(false);

  const [answers, setAnswers] = useState<Record<number, OptionId>>({});
  const [submitting, setSubmitting] = useState(false);
  const [outcome, setOutcome] = useState<AdaptationOutcome | null>(null);
  const [showingNext, setShowingNext] = useState(false);

  const [startError, setStartError] = useState<FailureView | null>(null);

  // One gate per kind of request. Only the most recent request through a
  // gate may change the screen; going Home cancels both, so a lesson or
  // a marked assessment that arrives after the learner has left is
  // dropped rather than resurrected over whatever they are doing now.
  const learnGate = useRef(new RequestGate());
  // Where the learner had got to in each video, by job. A ref, not
  // state: it changes several times a second during playback and nothing
  // on screen depends on it until the player is mounted again after Back.
  const videoPositions = useRef<Record<string, number>>({});
  const submitGate = useRef(new RequestGate());
  const [submitError, setSubmitError] = useState<SubmitFailure | null>(null);
  const [lastCorrelation, setLastCorrelation] = useState<string | null>(null);

  // Read the stored session once, then follow it. The listener covers a
  // token refresh, a sign-out in another tab, and an expiry — none of
  // which this component should have to poll for.
  useEffect(() => {
    let cancelled = false;

    void currentSession().then((found) => {
      if (cancelled) return;
      setSession(found);
      setChecked(true);
    });

    const stop = onAuthChange((next) => {
      if (cancelled) return;
      setSession(next);
      setChecked(true);
    });

    return () => {
      cancelled = true;
      stop();
    };
  }, []);

  function clearSession() {
    // Anything still in flight belongs to the lesson being cleared.
    submitGate.current.cancel();
    setSubmitting(false);
    setLesson(null);
    setOutcome(null);
    setAnswers({});
    setMode(null);
    setLastMode(null);
    setInteractiveLesson(false);
    setInteractiveNext(false);
    setShowingNext(false);
    setSubmitError(null);
    videoPositions.current = {};
  }

  async function handleStart(prompt: string) {
    // One lesson at a time. A second click before the screen has changed
    // would otherwise start a second pipeline of model calls — twice the
    // quota for a lesson nobody would see.
    if (learnGate.current.pending) return;

    setRequest(prompt);
    setStartError(null);
    clearSession();
    setProgress(null);
    setPhase("loading");

    // The prompt goes as typed. No parsing, no concept detection, and no
    // identity: the access token says who is asking.
    //
    // The server answers at once with a job and this polls it, so the
    // loading screen shows the stage the lesson has really reached
    // within a second instead of a blank wait. The gate is unchanged:
    // it still owns the deadline, and a result — or a progress report —
    // from a request the learner has left is dropped.
    const result = await guarded(
      learnGate.current,
      (signal) =>
        prepareLesson(prompt, signal, (reported) => {
          if (!signal.aborted) setProgress(reported);
        }),
      LEARN_TIMEOUT_MS,
    );

    // The learner went Home or asked something else while this ran.
    // Nothing here may touch the screen — not the lesson, not the error,
    // not the phase.
    if (result.status === "stale") return;

    setLastCorrelation(correlationId());
    if (result.status === "ok") {
      setLesson(result.value);
      setPhase("session");
      setHasLearnedBefore(true);
      return;
    }
    if (isCancellation(result.error)) return;
    setStartError(describeLearnFailure(result.error));
    setPhase("input");
  }

  async function handleSubmitAssessment() {
    if (!lesson || submitting) return;

    const questions = lesson.assessment.questions;
    if (questions.length === 0) return;

    setSubmitting(true);
    setSubmitError(null);

    // The session objects go back exactly as they arrived; the
    // assessment goes back as the handle it was given, because its answer
    // key never came to the browser. Every answer travels in this one
    // request: one sitting is one learning attempt.
    //
    // Through a gate, like /learn. Grading makes two model calls, and a
    // learner who goes Home and starts another concept meanwhile must not
    // have this result attached to the NEW lesson when it lands.
    const result = await guarded(submitGate.current, (signal) =>
      submitAssessment(
        {
          concept: lesson.concept,
          plan: lesson.plan,
          visual_explanation: lesson.visual_explanation,
          submission: {
            assessment_id: lesson.assessment.assessment_id,
            answers: buildAnswers(lesson.assessment, answers),
          },
        },
        signal,
      ),
    );
    if (result.status === "stale") return;

    setSubmitting(false);
    setLastCorrelation(correlationId());
    if (result.status === "ok") {
      setOutcome(result.value);
      setShowingNext(false);
      setInteractiveNext(false);
      return;
    }
    if (isCancellation(result.error)) return;
    setSubmitError(describeSubmitFailure(result.error));
  }

  /**
   * Back to the question box, from anywhere in a lesson.
   *
   * The same reset as "Learn another thing", plus a scroll to the top: a
   * lesson page is long, and arriving home halfway down it would look
   * like nothing happened. The auth session is untouched, so this never
   * signs anyone out. Clearing the lesson unmounts the video, which
   * cancels its poll; no request is made, so no job can be created or
   * duplicated by going home.
   */
  function handleHome() {
    // Abandon a lesson still being prepared. Its fetch is aborted and its
    // result, if the server finishes it anyway, is ignored — so going
    // Home is never undone by a response arriving afterwards.
    learnGate.current.cancel();
    handleLearnSomethingElse();
    setProfileOpen(false);
    window.scrollTo({ top: 0 });
  }

  /**
   * From the text or video view back to this lesson's choice.
   *
   * Not Home. Nothing is cancelled, cleared or requested: the lesson,
   * its assessment, the answers ticked so far and the video job all
   * stay, and only the view changes. The video's poll carries on too —
   * it follows the lesson, not the screen — so choosing Video again
   * finds it where it was.
   */
  function handleBackToOptions() {
    setLastMode(mode);
    setMode((current) => backToLessonOptions({ mode: current }).mode);
    window.scrollTo({ top: 0 });
  }

  function openProfile() {
    setLanding(false);
    setProfileOpen(true);
    window.scrollTo({ top: 0 });
  }

  /** To the landing page, leaving any lesson exactly as Home does. */
  function handleAbout() {
    handleHome();
    setLanding(true);
  }

  function openAuth(mode: AuthMode) {
    setAuthMode(mode);
    setLanding(false);
    window.scrollTo({ top: 0 });
  }

  function handleLearnSomethingElse() {
    setPhase("input");
    clearSession();
    setRequest("");
    setStartError(null);
  }

  /** Ask for the same concept again. /learn records nothing, so this is safe. */
  function handleTryConceptAgain() {
    if (request.trim()) void handleStart(request);
  }

  async function handleSignOut() {
    // Clear what is on screen before the session goes, so a stale lesson
    // cannot be left rendered behind the login form.
    learnGate.current.cancel();
    clearSession();
    setPhase("input");
    setRequest("");
    setStartError(null);
    setHasLearnedBefore(false);
    setProfileOpen(false);
    setLanding(true);
    await signOut();
  }

  // Both videos are followed until they settle. The hooks run on every
  // render, so they cannot sit inside the JSX branches that decide which
  // one is on screen — or behind the authentication gate below.
  const sessionVideo = useLessonVideo(lesson?.video ?? null);
  const adaptedVideo = useLessonVideo(outcome?.next_video ?? null);

  const learning = lesson !== null && mode !== null;
  const next = outcome ? nextLessonView(outcome) : null;

  // Continue only means something when there is a generated lesson
  // waiting to be revealed. For the other two states NextLessonView
  // offers the actions that actually apply, so nothing is duplicated.
  const onContinue =
    next?.kind === "generated" && !showingNext
      ? () => setShowingNext(true)
      : undefined;

  const auth = phaseFor(session, checked, isConfigured());

  // Nothing below this gate renders without a session, which is the
  // point: the learning interface is not reachable by a browser that has
  // not authenticated, and the API behind it would refuse anyway.
  if (auth === "signed-out" && landing) {
    return (
      <AppShell account={null} wide>
        <Landing
          signedIn={false}
          onStart={() => openAuth("sign-up")}
          onSignIn={() => openAuth("sign-in")}
        />
      </AppShell>
    );
  }

  if (auth !== "signed-in") {
    return (
      <AppShell
        account={null}
        onBrand={auth === "signed-out" ? () => setLanding(true) : undefined}
      >
        {auth === "unconfigured" && <AuthUnconfigured />}
        {auth === "signed-out" && (
          // Keyed so choosing the other form on the landing page opens
          // that form, not whichever one was last on screen.
          <AuthScreen key={authMode} initialMode={authMode} />
        )}
        {auth === "checking" && (
          <div className="auth appear" role="status" aria-live="polite">
            <p className="hint">Checking your session…</p>
          </div>
        )}
      </AppShell>
    );
  }

  if (profileOpen) {
    return (
      <AppShell
        account={displayName(session)}
        onSignOut={handleSignOut}
        onHome={handleHome}
        onBrand={handleAbout}
      >
        <ProfileView
          account={displayName(session)}
          onStartLearning={handleHome}
          onBack={() => {
            setProfileOpen(false);
            window.scrollTo({ top: 0 });
          }}
        />
      </AppShell>
    );
  }

  if (landing && phase === "input") {
    return (
      <AppShell
        account={displayName(session)}
        onSignOut={handleSignOut}
        onProfile={openProfile}
        wide
      >
        <Landing signedIn onStart={() => setLanding(false)} />
      </AppShell>
    );
  }

  return (
    <AppShell
      account={displayName(session)}
      onSignOut={handleSignOut}
      onHome={showsHome(phase) ? handleHome : undefined}
      onBrand={handleAbout}
      onProfile={openProfile}
    >
      {phase === "loading" && (
        <LearningLoading onCancel={handleHome} progress={progress} />
      )}

      {phase === "input" && (
        <>
          {startError && (
            <div style={{ marginBottom: 24 }}>
              <ErrorState
                title={startError.title}
                message={startError.message}
                // Offered only when pressing it could work. A quota or
                // configuration failure shows its message and no button.
                onRetry={
                  startError.retry && request.trim()
                    ? handleTryConceptAgain
                    : undefined
                }
                retryLabel="Try that request again"
              />
            </div>
          )}
          <LearningInput
            onSubmit={handleStart}
            busy={false}
            returning={hasLearnedBefore}
          />
        </>
      )}

      {phase === "session" && lesson && (
        <>
          <MentorUnderstandsSection
            request={request}
            lesson={lesson}
            compact={learning}
          />

          {!learning && (
            <LearningModeChoice
              plan={lesson.plan}
              onChoose={setMode}
              lastMode={lastMode}
              answered={Object.keys(answers).length}
              total={lesson.assessment.questions.length}
            />
          )}

          {learning && (
            <>
              <section className="appear">
                <LessonModeBar
                  mode={mode}
                  onSwitch={() => setMode(mode === "text" ? "visual" : "text")}
                  onBack={handleBackToOptions}
                />

                {mode === "text" ? (
                  <ConceptExplanationView explanation={lesson.explanation} />
                ) : sessionVideo.video && !interactiveLesson ? (
                  <VideoLessonView
                    state={sessionVideo}
                    onUseInteractive={() => setInteractiveLesson(true)}
                    startAt={videoPositions.current[sessionVideo.video.job_id] ?? 0}
                    onPosition={(seconds) => {
                      const id = sessionVideo.video?.job_id;
                      if (id) videoPositions.current[id] = seconds;
                    }}
                  />
                ) : (
                  <VisualExplanationView
                    explanation={lesson.visual_explanation}
                    resetKey={`initial-${lesson.concept.concept}`}
                  />
                )}
              </section>

              <LearningPlanView plan={lesson.plan} />

              {!outcome && (
                <AssessmentView
                  assessment={lesson.assessment}
                  answers={answers}
                  onSelect={(number, option) =>
                    setAnswers((current) => ({ ...current, [number]: option }))
                  }
                  onSubmit={handleSubmitAssessment}
                  busy={submitting}
                />
              )}
            </>
          )}

          {submitError && (
            <section className="appear">
              <ErrorState
                title="Mentor couldn't mark your answers"
                message={submitError.message}
                onRetry={
                  submitError.action === "retry"
                    ? handleSubmitAssessment
                    : submitError.action === "restart"
                      ? handleTryConceptAgain
                      : undefined
                }
                retryLabel={
                  submitError.action === "retry"
                    ? "Try marking again"
                    : "Start this concept again"
                }
              />
            </section>
          )}

          {outcome && next && (
            <>
              <AssessmentResultView
                review={outcome.review}
                result={outcome.result}
              />

              <LearningJourney concept={lesson.concept} outcome={outcome} />

              <AdaptationView outcome={outcome} onContinue={onContinue} />

              {(next.kind !== "generated" || showingNext) && (
                <NextLessonView
                  view={next}
                  videoState={adaptedVideo}
                  preferInteractive={interactiveNext}
                  onUseInteractive={() => setInteractiveNext(true)}
                  onTryConceptAgain={handleTryConceptAgain}
                  onLearnSomethingElse={handleLearnSomethingElse}
                />
              )}
            </>
          )}

          {learning && (
            <section className="appear">
              <DemoDetails
                userId={userId(session)}
                account={displayName(session)}
                session={lesson}
                outcome={outcome}
                sessionVideo={sessionVideo}
                adaptedVideo={adaptedVideo}
                correlationId={lastCorrelation}
              />
            </section>
          )}

          {outcome && (
            <section className="appear">
              <button
                type="button"
                className="btn btn-secondary"
                onClick={handleLearnSomethingElse}
              >
                Learn another thing
              </button>
            </section>
          )}
        </>
      )}
    </AppShell>
  );
}

/**
 * Turn a failed submission into something the learner can act on.
 *
 * Three cases, and the distinctions matter.
 *
 * A 401 means the session ended — expired, or signed out in another
 * tab. Retrying with the same dead credential fails identically, and
 * the auth listener is already swapping the screen, so nothing is
 * offered.
 *
 * A 404 means the server has no record of the assessment handle: either
 * it restarted with the in-memory store, or the handle is not this
 * learner's. Retrying cannot bring it back either.
 *
 * Everything else is worth one more attempt, and the backend's
 * idempotency makes that attempt harmless if the first one landed.
 */
function describeSubmitFailure(caught: unknown): SubmitFailure {
  if (caught instanceof MentorApiError && caught.unauthenticated) {
    return { message: caught.message, action: "none" };
  }

  if (caught instanceof MentorApiError && caught.status === 404) {
    return {
      message:
        "This assessment is no longer available on the server, which " +
        "usually means it restarted. Your answers weren't recorded — you " +
        "can start this concept again.",
      action: "restart",
    };
  }

  // The backend said retrying will not help — an exhausted quota, a
  // missing key, a malformed submission. Nothing is offered, because a
  // button would only produce the same failure again. Grading happens
  // before anything is recorded, so the answers are safe to resubmit
  // later: nothing was counted.
  if (caught instanceof MentorApiError && caught.retryable === false) {
    return { message: caught.message, action: "none" };
  }

  if (caught instanceof MentorApiError) {
    return { message: caught.message, action: "retry" };
  }

  return {
    message: "Something went wrong marking your answers. Please try again.",
    action: "retry",
  };
}

/**
 * How Mentor read the request, full size while it is the only thing on
 * screen and condensed to one line once the learner is actually learning.
 */
function MentorUnderstandsSection({
  request,
  lesson,
  compact,
}: {
  request: string;
  lesson: LearningSession;
  compact: boolean;
}) {
  const { concept } = lesson;

  if (compact) {
    return (
      <section className="appear">
        <div className="learning-tag">
          <span className="eyebrow eyebrow-flush">You're learning</span>
          <h2>{concept.concept}</h2>
          <span className="badge badge-accent">{concept.difficulty}</span>
        </div>
      </section>
    );
  }

  return <MentorUnderstands request={request} concept={concept} />;
}

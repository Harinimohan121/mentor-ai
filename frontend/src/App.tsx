import { useState } from "react";
import { MentorApiError, startLearning, submitAssessment } from "./api/mentorApi";
import type {
  AdaptationOutcome,
  LearningSession,
  OptionId,
  SubmittedAnswer,
} from "./api/types";
import { AppShell, ErrorState } from "./components/AppShell";
import { AdaptationView } from "./components/AdaptationView";
import { AssessmentResultView } from "./components/AssessmentResultView";
import { AssessmentView } from "./components/AssessmentView";
import { ConceptExplanationView } from "./components/ConceptExplanationView";
import { LearningInput } from "./components/LearningInput";
import { LearningLoading } from "./components/LearningLoading";
import { LearningModeChoice } from "./components/LearningModeChoice";
import type { LearningMode } from "./components/LearningModeChoice";
import { LearningPlanView } from "./components/LearningPlanView";
import { MentorUnderstands } from "./components/MentorUnderstands";
import { VideoLessonView } from "./components/VideoLessonView";
import { useLessonVideo } from "./components/useLessonVideo";
import { VisualExplanationView } from "./components/VisualExplanationView";

/**
 * Session state only.
 *
 * Deliberately absent: mastery, misconceptions, learner history, marking,
 * adaptation logic. Those live in the backend, and a second copy here
 * would be a copy that drifts. The browser holds the last responses so it
 * can render them and hand the session objects back on submit, plus two
 * things that are genuinely its own — which explanation is on screen, and
 * which options the learner has ticked so far.
 *
 * The flow:
 *   input -> loading -> understand -> learn (text | visual) -> result
 */

type Phase = "input" | "loading" | "session";

export default function App() {
  const [learnerId, setLearnerId] = useState("L001");
  const [phase, setPhase] = useState<Phase>("input");
  const [hasLearnedBefore, setHasLearnedBefore] = useState(false);

  const [request, setRequest] = useState("");
  const [session, setSession] = useState<LearningSession | null>(null);

  // Null until the learner picks — that is what makes it their choice.
  const [mode, setMode] = useState<LearningMode | null>(null);

  // Visual mode plays the rendered video by default. A learner can drop
  // to the interactive frames — same lesson, stepped by hand — and a
  // failed render sends them there automatically.
  const [preferInteractive, setPreferInteractive] = useState(false);

  const [answers, setAnswers] = useState<Record<number, OptionId>>({});
  const [submitting, setSubmitting] = useState(false);
  const [outcome, setOutcome] = useState<AdaptationOutcome | null>(null);
  const [showingNext, setShowingNext] = useState(false);

  const [error, setError] = useState<string | null>(null);

  async function handleStart(prompt: string) {
    setRequest(prompt);
    setError(null);
    setOutcome(null);
    setAnswers({});
    setMode(null);
    setPreferInteractive(false);
    setShowingNext(false);
    setSession(null);
    setPhase("loading");

    try {
      // The prompt goes as typed. No parsing, no concept detection.
      const next = await startLearning(learnerId.trim(), prompt);
      setSession(next);
      setPhase("session");
      setHasLearnedBefore(true);
    } catch (caught) {
      setError(
        caught instanceof MentorApiError
          ? caught.message
          : "Something went wrong starting this session. Please try again.",
      );
      setPhase("input");
    }
  }

  async function handleSubmitAssessment() {
    if (!session || submitting) return;

    const questions = session.assessment.questions;
    if (questions.length === 0) return;

    // Every answer in one request: one sitting is one learning attempt.
    const submitted: SubmittedAnswer[] = questions.map((question) => ({
      number: question.number,
      selected_option_id: answers[question.number] ?? null,
    }));

    setSubmitting(true);
    setError(null);

    try {
      // The session objects go back exactly as they arrived; the
      // assessment goes back as the handle it was given, because its
      // answer key never came to the browser.
      const next = await submitAssessment({
        learner_id: learnerId.trim(),
        concept: session.concept,
        plan: session.plan,
        visual_explanation: session.visual_explanation,
        submission: {
          assessment_id: session.assessment.assessment_id,
          answers: submitted,
        },
      });
      setOutcome(next);
      setShowingNext(false);
    } catch (caught) {
      setError(
        caught instanceof MentorApiError
          ? caught.message
          : "Something went wrong marking your answers. Please try again.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  function handleLearnSomethingElse() {
    // The learner ID is kept on purpose: it is what lets the backend
    // build on what this person has already studied.
    setPhase("input");
    setSession(null);
    setOutcome(null);
    setAnswers({});
    setMode(null);
    setPreferInteractive(false);
    setShowingNext(false);
    setRequest("");
    setError(null);
  }

  // Both videos are followed until they settle. The hooks run on
  // every render, so they cannot sit inside the JSX branches that
  // decide which one is on screen.
  const sessionVideo = useLessonVideo(session?.video ?? null);
  const adaptedVideo = useLessonVideo(outcome?.next_video ?? null);

  const nextExplanation = outcome?.next_visual_explanation ?? null;
  const nextIsHarder = outcome?.decision.action === "increase_difficulty";
  const learning = session !== null && mode !== null;

  // What Continue does depends on what the backend actually produced.
  // move_to_next and reassess return a decision and no new content, so
  // the only honest thing to offer there is a fresh concept.
  let onContinue: (() => void) | undefined;
  if (!nextExplanation) {
    onContinue = handleLearnSomethingElse;
  } else if (!showingNext) {
    onContinue = () => setShowingNext(true);
  }

  return (
    <AppShell learnerId={phase === "input" && !hasLearnedBefore ? null : learnerId}>
      {phase === "loading" && <LearningLoading />}

      {phase === "input" && (
        <>
          {error && (
            <div style={{ marginBottom: 24 }}>
              <ErrorState title="Mentor couldn't start" message={error} />
            </div>
          )}
          <LearningInput
            learnerId={learnerId}
            onLearnerIdChange={setLearnerId}
            onSubmit={handleStart}
            busy={false}
            returning={hasLearnedBefore}
          />
        </>
      )}

      {phase === "session" && session && (
        <>
          <MentorUnderstandsSection
            request={request}
            session={session}
            compact={learning}
          />

          {!learning && (
            <LearningModeChoice plan={session.plan} onChoose={setMode} />
          )}

          {learning && (
            <>
              <section className="appear">
                <div className="mode-bar">
                  <p className="eyebrow eyebrow-flush">
                    {mode === "text"
                      ? "Reading it through"
                      : "Watching it happen"}
                  </p>
                  <button
                    type="button"
                    className="text-btn"
                    onClick={() => setMode(mode === "text" ? "visual" : "text")}
                  >
                    {mode === "text"
                      ? "Watch it instead →"
                      : "Read it instead →"}
                  </button>
                </div>

                {mode === "text" ? (
                  <ConceptExplanationView explanation={session.explanation} />
                ) : sessionVideo && !preferInteractive ? (
                  <VideoLessonView
                    video={sessionVideo}
                    onUseInteractive={() => setPreferInteractive(true)}
                  />
                ) : (
                  <VisualExplanationView
                    explanation={session.visual_explanation}
                    resetKey={`initial-${session.concept.concept}`}
                  />
                )}
              </section>

              <LearningPlanView plan={session.plan} />

              {!outcome && (
                <AssessmentView
                  assessment={session.assessment}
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

          {error && (
            <section className="appear">
              <ErrorState title="Mentor couldn't respond" message={error} />
            </section>
          )}

          {outcome && (
            <>
              <AssessmentResultView
                review={outcome.review}
                result={outcome.result}
              />

              <AdaptationView
                decision={outcome.decision}
                onContinue={onContinue}
              />

              {nextExplanation && showingNext && (
                <section className="appear">
                  <p className="eyebrow">
                    {nextIsHarder
                      ? "Mentor's harder explanation"
                      : "Mentor's next explanation"}
                  </p>
                  {/* The adapted lesson gets its own video. The same two
                      components serve it, whichever action produced it. */}
                  {adaptedVideo && !preferInteractive ? (
                    <VideoLessonView
                      video={adaptedVideo}
                      onUseInteractive={() => setPreferInteractive(true)}
                    />
                  ) : (
                    <VisualExplanationView
                      explanation={nextExplanation}
                      resetKey={`next-${nextExplanation.title}`}
                    />
                  )}
                </section>
              )}

              <section className="appear">
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={handleLearnSomethingElse}
                >
                  Learn another thing
                </button>
              </section>
            </>
          )}
        </>
      )}
    </AppShell>
  );
}

/**
 * How Mentor read the request, full size while it is the only thing on
 * screen and condensed to one line once the learner is actually learning.
 */
function MentorUnderstandsSection({
  request,
  session,
  compact,
}: {
  request: string;
  session: LearningSession;
  compact: boolean;
}) {
  const { concept } = session;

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

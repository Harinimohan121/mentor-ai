import { useState } from "react";
import { MentorApiError, startLearning, submitAnswer } from "./api/mentorApi";
import type { AdaptationOutcome, LearningSession } from "./api/types";
import { AppShell, ErrorState } from "./components/AppShell";
import { AdaptationView } from "./components/AdaptationView";
import { AssessmentResultView } from "./components/AssessmentResultView";
import { AssessmentView } from "./components/AssessmentView";
import { LearningInput } from "./components/LearningInput";
import { LearningLoading } from "./components/LearningLoading";
import { LearningPlanView } from "./components/LearningPlanView";
import { MentorUnderstands } from "./components/MentorUnderstands";
import { VisualExplanationView } from "./components/VisualExplanationView";

/**
 * Session state only.
 *
 * Deliberately absent: mastery, misconceptions, learner history,
 * adaptation logic. Those live in the backend's learner model, and a
 * second copy here would be a copy that drifts. The browser holds the
 * last responses so it can render them and hand the session objects back
 * on submit, nothing more.
 */

type Phase = "input" | "loading" | "session";

export default function App() {
  const [learnerId, setLearnerId] = useState("L001");
  const [phase, setPhase] = useState<Phase>("input");
  const [hasLearnedBefore, setHasLearnedBefore] = useState(false);

  const [request, setRequest] = useState("");
  const [session, setSession] = useState<LearningSession | null>(null);

  const [answer, setAnswer] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [outcome, setOutcome] = useState<AdaptationOutcome | null>(null);

  const [error, setError] = useState<string | null>(null);

  async function handleStart(prompt: string) {
    setRequest(prompt);
    setError(null);
    setOutcome(null);
    setAnswer("");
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

  async function handleSubmitAnswer() {
    if (!session || submitting) return;
    const question = session.assessment.questions[0];
    if (!question || answer.trim().length === 0) return;

    setSubmitting(true);
    setError(null);

    try {
      // The session objects go back exactly as they arrived.
      const next = await submitAnswer({
        learner_id: learnerId.trim(),
        concept: session.concept,
        plan: session.plan,
        visual_explanation: session.visual_explanation,
        question,
        answer: answer.trim(),
      });
      setOutcome(next);
    } catch (caught) {
      setError(
        caught instanceof MentorApiError
          ? caught.message
          : "Something went wrong evaluating your answer. Please try again.",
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
    setAnswer("");
    setRequest("");
    setError(null);
  }

  const nextExplanation = outcome?.next_visual_explanation ?? null;
  const nextIsHarder = outcome?.decision.action === "increase_difficulty";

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
          <MentorUnderstands request={request} concept={session.concept} />

          <LearningPlanView plan={session.plan} />

          <section className="appear">
            <p className="eyebrow">Visual explanation</p>
            <VisualExplanationView
              explanation={session.visual_explanation}
              resetKey={`initial-${session.concept.concept}`}
            />
          </section>

          {!outcome && (
            <AssessmentView
              assessment={session.assessment}
              answer={answer}
              onAnswerChange={setAnswer}
              onSubmit={handleSubmitAnswer}
              busy={submitting}
            />
          )}

          {error && (
            <section className="appear">
              <ErrorState title="Mentor couldn't respond" message={error} />
            </section>
          )}

          {outcome && (
            <>
              <AssessmentResultView result={outcome.result} />
              <AdaptationView decision={outcome.decision} />

              {nextExplanation && (
                <section className="appear">
                  <p className="eyebrow">
                    {nextIsHarder
                      ? "Mentor's harder explanation"
                      : "Mentor's next explanation"}
                  </p>
                  <VisualExplanationView
                    explanation={nextExplanation}
                    resetKey={`next-${nextExplanation.title}`}
                  />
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

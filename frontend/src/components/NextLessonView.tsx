import type { NextLessonView as View } from "../lib/nextLesson";
import type { LessonVideoState } from "./useLessonVideo";
import { VideoLessonView } from "./VideoLessonView";
import { VisualExplanationView } from "./VisualExplanationView";

/**
 * What happened after the attempt — all three of the things that can
 * happen.
 *
 * The backend distinguishes generated, not_required and unavailable,
 * and the point of this component is that they are never rendered as
 * the same thing. "No further lesson was needed" is good news;
 * "a lesson was needed and could not be built" is a failure the learner
 * is owed an honest account of. Collapsing them into one empty space
 * would quietly turn the second into the first.
 *
 * On 'unavailable' the offer is to start this concept again, not to
 * resubmit. Resubmitting the same assessment handle replays the
 * recorded outcome by design — the attempt is committed and must not be
 * counted twice — so a "retry" button there would return the same empty
 * result every time. Asking for the concept again builds a fresh
 * lesson and records nothing, which is a retry that can actually work.
 */

interface Props {
  view: View;
  videoState: LessonVideoState;
  preferInteractive: boolean;
  onUseInteractive: () => void;
  /** Re-runs the original request. Safe: /learn records nothing. */
  onTryConceptAgain: () => void;
  onLearnSomethingElse: () => void;
}

export function NextLessonView({
  view,
  videoState,
  preferInteractive,
  onUseInteractive,
  onTryConceptAgain,
  onLearnSomethingElse,
}: Props) {
  if (view.kind === "not_required") {
    return (
      <section className="appear">
        <p className="eyebrow">Where that leaves you</p>
        <div className="panel next-done">
          <p className="next-done-title">
            You're ready to move on from this concept.
          </p>
          <p className="muted">
            Mentor didn't prepare another lesson here, because your answers
            didn't call for one.
          </p>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={onLearnSomethingElse}
          >
            Learn something else →
          </button>
        </div>
      </section>
    );
  }

  if (view.kind === "unavailable") {
    return (
      <section className="appear">
        <p className="eyebrow">Mentor's next explanation</p>
        <div className="panel next-unavailable" role="status">
          <p className="next-unavailable-title">
            The next lesson isn't ready
          </p>
          {/* The backend's own sentence. It is written to be read by a
              learner and never carries a traceback or a path. */}
          <p className="muted">{view.reason}</p>
          <div className="next-actions">
            <button
              type="button"
              className="btn btn-primary"
              onClick={onTryConceptAgain}
            >
              Try this concept again →
            </button>
            <button
              type="button"
              className="text-btn"
              onClick={onLearnSomethingElse}
            >
              Learn something else →
            </button>
          </div>
        </div>
      </section>
    );
  }

  return (
    <section className="appear">
      <p className="eyebrow">
        {view.harder
          ? "Mentor's harder explanation"
          : "Mentor's next explanation"}
      </p>

      {/* The adapted lesson gets its own video job, polled by the same
          hook. Nothing here submits one — the job arrived with the
          response. */}
      {view.video && !preferInteractive ? (
        <VideoLessonView state={videoState} onUseInteractive={onUseInteractive} />
      ) : (
        <VisualExplanationView
          explanation={view.explanation}
          resetKey={`next-${view.explanation.title}`}
        />
      )}
    </section>
  );
}

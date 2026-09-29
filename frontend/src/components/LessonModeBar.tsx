import type { LessonMode } from "../lib/navigation";

/**
 * The bar above a lesson being read or watched.
 *
 * Two ways to move, and they go different places. "Back" returns to
 * this lesson's text / video choice — the lesson, its assessment and
 * any answers stay exactly as they are, and nothing is requested. Home,
 * in the header, is the other one: it leaves the lesson altogether.
 */

interface Props {
  mode: LessonMode;
  onSwitch: () => void;
  onBack: () => void;
}

export function LessonModeBar({ mode, onSwitch, onBack }: Props) {
  return (
    <div className="mode-bar">
      <div className="mode-bar-start">
        <button
          type="button"
          className="back-btn"
          onClick={onBack}
          aria-label="Back to this lesson's text and video options"
        >
          <span aria-hidden="true">←</span> Back
        </button>
        <p className="eyebrow eyebrow-flush">
          {mode === "text" ? "Reading it through" : "Watching it happen"}
        </p>
      </div>
      <button type="button" className="text-btn" onClick={onSwitch}>
        {mode === "text" ? "Watch it instead →" : "Read it instead →"}
      </button>
    </div>
  );
}

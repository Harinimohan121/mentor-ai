import { useEffect, useState } from "react";
import type { VisualExplanation, VisualState } from "../api/types";

/**
 * Renders one backend-generated VisualExplanation, a frame at a time.
 *
 * Used unchanged for the first explanation, a re-explanation and a
 * harder one — the component only ever receives a VisualExplanation and
 * knows nothing about why it was produced.
 *
 * It renders exactly what the backend sent: same elements, same order,
 * same states. The only thing it decides is which frame is on screen.
 */

/** A short word per state, so the meaning does not rest on colour alone. */
const STATE_MARK: Record<VisualState, string> = {
  default: "",
  highlighted: "checking",
  eliminated: "ruled out",
  found: "found",
};

interface Props {
  explanation: VisualExplanation;
  /** Resets to frame 1 when this changes, so a new explanation starts at its beginning. */
  resetKey?: string;
}

export function VisualExplanationView({ explanation, resetKey }: Props) {
  const [index, setIndex] = useState(0);
  const frames = explanation.steps;

  useEffect(() => {
    setIndex(0);
  }, [resetKey, explanation]);

  if (frames.length === 0) {
    return (
      <p className="unsupported">
        Mentor didn't produce any frames for this explanation.
      </p>
    );
  }

  const safeIndex = Math.min(index, frames.length - 1);
  const frame = frames[safeIndex];
  const isFirst = safeIndex === 0;
  const isLast = safeIndex === frames.length - 1;

  return (
    <div className="visual">
      <div className="visual-head">
        <h3>{explanation.title}</h3>
        <p className="muted">{explanation.description}</p>
      </div>

      <div className="stage">
        {explanation.visual_type === "array" ? (
          <div className="elements-scroll">
            <div className="elements">
              {frame.elements.map((element, position) => (
                <div
                  /* position is the identity here: the backend sends a
                     full array per frame and values can repeat */
                  key={position}
                  className="el"
                  data-state={element.state}
                >
                  {element.value}
                  <span className="el-mark">{STATE_MARK[element.state]}</span>
                </div>
              ))}
            </div>
          </div>
        ) : (
          <p className="unsupported">
            Mentor described this as a “{explanation.visual_type}”
            visualization, which this view can't draw yet.
          </p>
        )}

        <p className="frame-caption">{frame.explanation}</p>
      </div>

      <div className="visual-nav">
        <button
          type="button"
          className="btn btn-secondary"
          onClick={() => setIndex((current) => Math.max(0, current - 1))}
          disabled={isFirst}
        >
          ← Previous
        </button>

        <div className="pips">
          <div className="pip-row" aria-hidden="true">
            {frames.map((step, position) => (
              <span
                key={step.step}
                className="pip"
                data-on={position <= safeIndex}
              />
            ))}
          </div>
          <span className="step-count">
            Step {safeIndex + 1} / {frames.length}
          </span>
        </div>

        <button
          type="button"
          className="btn btn-secondary"
          onClick={() =>
            setIndex((current) => Math.min(frames.length - 1, current + 1))
          }
          disabled={isLast}
        >
          Next →
        </button>
      </div>
    </div>
  );
}

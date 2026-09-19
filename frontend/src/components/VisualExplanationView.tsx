import { useCallback, useEffect, useState } from "react";
import type { VisualExplanation, VisualState } from "../api/types";

/**
 * Plays one backend-generated VisualExplanation as an animation.
 *
 * Used unchanged for the first explanation, a re-explanation and a harder
 * one — the component only ever receives a VisualExplanation and knows
 * nothing about why it was produced, or what concept it is about.
 *
 * It renders exactly what the backend sent: same elements, same order,
 * same states, same words. The only things it decides are which frame is
 * on screen and when to advance. Every caption is `frame.explanation`,
 * written by the Visual Explanation Agent; there is no narration here.
 *
 * What makes generic animation possible is that each frame carries the
 * complete picture. Nothing has to be diffed or inferred: the component
 * swaps the state on each position and lets CSS transition between them,
 * so a concept it has never seen animates the same way.
 */

/** A short word per state, so the meaning does not rest on colour alone. */
const STATE_MARK: Record<VisualState, string> = {
  default: "",
  highlighted: "checking",
  eliminated: "ruled out",
  found: "found",
};

/** How long each frame holds during automatic playback. */
const FRAME_MS = 2600;

interface Props {
  explanation: VisualExplanation;
  /** Resets to frame 1 when this changes, so a new explanation starts at its beginning. */
  resetKey?: string;
  /** Start playing on mount. Off for an explanation the learner scrolled back to. */
  autoPlay?: boolean;
}

export function VisualExplanationView({
  explanation,
  resetKey,
  autoPlay = true,
}: Props) {
  const frames = explanation.steps;
  const total = frames.length;

  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(autoPlay && total > 1);
  const [finished, setFinished] = useState(false);

  // Restart whenever a different explanation arrives.
  useEffect(() => {
    setIndex(0);
    setFinished(false);
    setPlaying(autoPlay && total > 1);
  }, [resetKey, explanation, autoPlay, total]);

  // Automatic playback: one timer, cleared on every change, so pausing or
  // stepping manually cannot leave a stale tick queued behind it.
  useEffect(() => {
    if (!playing || total === 0) return;

    const timer = window.setTimeout(() => {
      setIndex((current) => {
        if (current >= total - 1) {
          setPlaying(false);
          setFinished(true);
          return current;
        }
        return current + 1;
      });
    }, FRAME_MS);

    return () => window.clearTimeout(timer);
  }, [playing, index, total]);

  const goTo = useCallback(
    (next: number) => {
      // Any manual move takes over from playback — nothing is more
      // annoying than a timer fighting the button you just pressed.
      setPlaying(false);
      setFinished(false);
      setIndex(Math.max(0, Math.min(total - 1, next)));
    },
    [total],
  );

  const restart = useCallback(() => {
    setIndex(0);
    setFinished(false);
    setPlaying(true);
  }, []);

  if (total === 0) {
    return (
      <p className="unsupported">
        Mentor didn't produce any frames for this explanation.
      </p>
    );
  }

  const safeIndex = Math.min(index, total - 1);
  const frame = frames[safeIndex];
  const progress = total > 1 ? (safeIndex / (total - 1)) * 100 : 100;

  return (
    <div className="visual">
      <div className="visual-head">
        <h3>{explanation.title}</h3>
        <p className="muted">{explanation.description}</p>
      </div>

      <div className="stage" data-playing={playing}>
        {explanation.visual_type === "array" ? (
          <div className="elements-scroll">
            <div className="elements">
              {frame.elements.map((element, position) => (
                <div
                  /* position is the identity here: the backend sends a
                     full array per frame, values can repeat, and holding
                     position steady is what lets a cell transition from
                     one state to the next rather than being replaced */
                  key={position}
                  className="el"
                  data-state={element.state}
                >
                  <span className="el-value">{element.value}</span>
                  {STATE_MARK[element.state] && (
                    <span className="el-mark">
                      {STATE_MARK[element.state]}
                    </span>
                  )}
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

        {/* The caption is the frame's own text, and it is keyed by frame
            so React remounts it and the fade restarts on every step. */}
        <p className="frame-caption" key={frame.step}>
          {frame.explanation}
        </p>
      </div>

      <div className="player">
        <div className="track" aria-hidden="true">
          <div className="track-fill" style={{ width: `${progress}%` }} />
          <div className="track-ticks">
            {frames.map((step, position) => (
              <button
                key={step.step}
                type="button"
                className="tick"
                data-on={position <= safeIndex}
                onClick={() => goTo(position)}
                aria-label={`Step ${position + 1}`}
                tabIndex={-1}
              />
            ))}
          </div>
        </div>

        <div className="player-row">
          <div className="transport">
            <button
              type="button"
              className="icon-btn"
              onClick={() => goTo(safeIndex - 1)}
              disabled={safeIndex === 0}
              aria-label="Previous step"
              title="Previous step"
            >
              ‹
            </button>

            {finished ? (
              <button
                type="button"
                className="icon-btn icon-btn-primary"
                onClick={restart}
                aria-label="Play again"
                title="Play again"
              >
                ↺
              </button>
            ) : (
              <button
                type="button"
                className="icon-btn icon-btn-primary"
                onClick={() => setPlaying((on) => !on)}
                aria-label={playing ? "Pause" : "Play"}
                title={playing ? "Pause" : "Play"}
              >
                {playing ? "❚❚" : "▶"}
              </button>
            )}

            <button
              type="button"
              className="icon-btn"
              onClick={() => goTo(safeIndex + 1)}
              disabled={safeIndex === total - 1}
              aria-label="Next step"
              title="Next step"
            >
              ›
            </button>
          </div>

          <span className="step-count">
            {String(safeIndex + 1).padStart(2, "0")} / {String(total).padStart(2, "0")}
          </span>

          <button
            type="button"
            className="text-btn"
            onClick={restart}
            disabled={safeIndex === 0 && !playing && !finished}
          >
            ↺ Restart
          </button>
        </div>
      </div>

      {/* Announced to screen readers as the frame changes, since the
          animation itself carries no meaning for them. */}
      <p className="sr-only" aria-live="polite">
        Step {safeIndex + 1} of {total}. {frame.explanation}
      </p>
    </div>
  );
}

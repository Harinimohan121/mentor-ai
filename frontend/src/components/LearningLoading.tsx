import { useEffect, useState } from "react";
import type { LessonProgress } from "../lib/learningJob";
import { STAGE_LABELS, stageState } from "../lib/learningJob";
import { isSlow, loadingNote } from "../lib/navigation";

/**
 * Something true to look at while a lesson is prepared.
 *
 * The lesson is now a job on the server, and every poll says which
 * stage it has actually reached — so, unlike before, stages can be shown
 * as done and in progress, because the backend said so. Before the first
 * answer arrives nothing is known, and nothing is marked.
 *
 * It used to tick stages off on a five-second timer, which showed
 * "Writing the explanation" as done whether or not anything had been
 * written. That is not coming back: `progress` is the only thing that
 * moves a stage, and the clock is the only thing that moves on its own.
 *
 * There is always a way out. Cancelling abandons the wait, tells the
 * server to stop at its next stage, and drops the result if it arrives.
 */

interface Props {
  onCancel: () => void;
  /** What the backend last reported; null until it has said anything. */
  progress?: LessonProgress | null;
}

export function LearningLoading({ onCancel, progress = null }: Props) {
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    const started = Date.now();
    const timer = window.setInterval(() => {
      setElapsed(Math.floor((Date.now() - started) / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, []);

  const slow = isSlow(elapsed);

  return (
    <div className="loading appear">
      <div>
        <p className="eyebrow">Preparing your lesson</p>
        <h2>Mentor is preparing your lesson</h2>
      </div>

      <div className="loading-indeterminate" aria-hidden="true">
        <span />
      </div>

      <div>
        <p className="loading-heading">What Mentor is doing</p>
        <ol className="loading-steps">
          {STAGE_LABELS.map(([stage, label]) => {
            const state = stageState(stage, progress);
            return (
              <li
                key={stage}
                className="loading-step"
                // Only ever set from what the backend reported.
                data-state={state === "pending" ? undefined : state}
                aria-current={state === "active" ? "step" : undefined}
              >
                <span className="dot" aria-hidden="true" />
                <span>{label}</span>
                {state === "done" && <span className="sr-only"> — done</span>}
              </li>
            );
          })}
        </ol>
      </div>

      <p className="hint" role="status" aria-live="polite">
        {progress ? loadingNote(elapsed) : "Starting…"}
      </p>

      <div className="loading-actions">
        <button type="button" className="btn btn-secondary" onClick={onCancel}>
          {slow ? "Stop waiting and go back" : "Cancel"}
        </button>
        <span className="hint loading-clock">{elapsed}s</span>
      </div>
    </div>
  );
}

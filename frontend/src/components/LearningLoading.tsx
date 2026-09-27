import { useEffect, useState } from "react";
import { isSlow, loadingNote } from "../lib/navigation";

/**
 * Something honest to look at while /learn runs.
 *
 * The backend reports nothing until the whole lesson is ready — one
 * request, several model calls, no progress events. So this screen does
 * not pretend otherwise. It used to tick stages off on a five-second
 * timer, which showed "Writing the explanation" as done whether or not
 * anything had been written; now the stages are a description of what
 * Mentor does, with nothing marked complete, and the only thing that
 * moves is a clock that is actually true.
 *
 * Model calls are slow and sometimes very slow, so the screen says so
 * once a wait becomes unusual, and there is always a way out: cancelling
 * abandons the request, and its result is ignored if it ever arrives.
 */

const STAGES = [
  "Working out which concept you're asking about",
  "Writing an explanation and planning how to teach it",
  "Designing the visual lesson",
  "Writing questions to check your understanding",
];

interface Props {
  onCancel: () => void;
}

export function LearningLoading({ onCancel }: Props) {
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
        <h2>Mentor is putting this together</h2>
      </div>

      <div className="loading-indeterminate" aria-hidden="true">
        <span />
      </div>

      <div>
        <p className="loading-heading">What Mentor is doing</p>
        <ul className="loading-list">
          {STAGES.map((stage) => (
            <li key={stage}>{stage}</li>
          ))}
        </ul>
      </div>

      <p className="hint" role="status" aria-live="polite">
        {loadingNote(elapsed)}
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

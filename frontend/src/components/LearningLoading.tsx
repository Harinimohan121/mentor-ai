import { useEffect, useState } from "react";

/**
 * Something honest to look at while /learn runs.
 *
 * Building a session takes several model calls, so a bare spinner would
 * leave the learner staring at nothing. These lines advance on a timer:
 * they describe what Mentor is doing, but they are NOT progress events
 * from the backend, which reports nothing until the whole session is
 * ready. The last line therefore stays active until the response lands.
 */

const STAGES = [
  "Understanding your request",
  "Writing the explanation",
  "Preparing your learning path",
  "Building a visual explanation",
  "Writing your questions",
];

const STAGE_MS = 5200;

export function LearningLoading() {
  const [reached, setReached] = useState(0);

  useEffect(() => {
    if (reached >= STAGES.length - 1) return;
    const timer = window.setTimeout(
      () => setReached((current) => current + 1),
      STAGE_MS,
    );
    return () => window.clearTimeout(timer);
  }, [reached]);

  return (
    <div className="loading appear">
      <div>
        <p className="eyebrow">Preparing your session</p>
        <h2>Mentor is putting this together</h2>
      </div>

      <div className="loading-steps">
        {STAGES.map((stage, index) => (
          <div
            key={stage}
            className="loading-step"
            data-state={
              index < reached ? "done" : index === reached ? "active" : "waiting"
            }
          >
            <span className="dot" />
            <span>{stage}</span>
          </div>
        ))}
      </div>

      <p className="hint">This usually takes under a minute.</p>
    </div>
  );
}

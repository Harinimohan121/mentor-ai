import type { AssessmentResult } from "../api/types";

/**
 * The grade the backend gave, presented as feedback rather than a score.
 *
 * The number is shown because it is honest about how the answer was
 * read, but it is framed out of 1.00 and paired with the written
 * feedback rather than celebrated. Nothing here is calculated in the
 * browser.
 */

const VERDICT_LABEL = {
  struggling: "Still forming",
  partial: "Partly there",
  mastered: "Solid",
} as const;

interface Props {
  result: AssessmentResult;
}

export function AssessmentResultView({ result }: Props) {
  return (
    <section className="appear">
      <p className="eyebrow">Your result</p>
      <div className="panel">
        <div className="result-head">
          <span className="score" data-level={result.understanding}>
            {result.score.toFixed(2)}
          </span>
          <span className="score-scale">/ 1.00</span>
          <span className="verdict" data-level={result.understanding}>
            {VERDICT_LABEL[result.understanding]}
          </span>
        </div>
        <p className="feedback">{result.feedback}</p>
      </div>
    </section>
  );
}

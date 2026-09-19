import type { AssessmentResult, AssessmentReview, OptionId } from "../api/types";

/**
 * The marked assessment and what Mentor made of it.
 *
 * Two different things, shown as two different things. The tally is
 * arithmetic the backend did over the answer key; the verdict and the
 * feedback are its reading of which questions went wrong. Neither is
 * computed here — the browser has no key to mark against and does not
 * grade.
 *
 * The per-question review shows the correct answer, which is only safe
 * now: the learner has committed their choices, so this is teaching
 * rather than giving the game away.
 */

const VERDICT_LABEL = {
  struggling: "Still forming",
  partial: "Partly there",
  mastered: "Solid",
} as const;

interface Props {
  review: AssessmentReview;
  result: AssessmentResult;
}

export function AssessmentResultView({ review, result }: Props) {
  const percent = Math.round(review.score * 100);

  return (
    <section className="appear">
      <p className="eyebrow">Assessment result</p>

      <div className="panel">
        <div className="tally">
          <div className="tally-main">
            <span className="tally-correct" data-level={result.understanding}>
              {review.correct_count}
            </span>
            <span className="tally-of">/ {review.total_questions}</span>
            <span className="tally-label">correct</span>
          </div>

          <div className="tally-side">
            <div className="tally-stat">
              <span className="tally-stat-label">Score</span>
              <span className="tally-stat-value">{percent}%</span>
            </div>
            <div className="tally-stat">
              <span className="tally-stat-label">Understanding</span>
              <span className="verdict" data-level={result.understanding}>
                {VERDICT_LABEL[result.understanding]}
              </span>
            </div>
          </div>
        </div>

        <p className="feedback">{result.feedback}</p>
      </div>

      <div className="review">
        <p className="review-label">Question by question</p>

        {review.outcomes.map((outcome) => {
          const byId = new Map(outcome.options.map((o) => [o.id, o.text]));
          const picked = outcome.selected_option_id;

          return (
            <details
              key={outcome.number}
              className="rcard"
              data-correct={outcome.is_correct}
              /* Only the ones worth revisiting open themselves. */
              open={!outcome.is_correct}
            >
              <summary className="rcard-head">
                <span className="rmark" aria-hidden="true">
                  {outcome.is_correct ? "✓" : "✕"}
                </span>
                <span className="rquestion">
                  <span className="rnum">Question {outcome.number}</span>
                  {outcome.question}
                </span>
              </summary>

              <div className="rbody">
                <RLine
                  label="You chose"
                  optionId={picked}
                  text={picked ? byId.get(picked) : "Left unanswered"}
                  tone={outcome.is_correct ? "ok" : "bad"}
                />
                {!outcome.is_correct && (
                  <RLine
                    label="Correct answer"
                    optionId={outcome.correct_option_id}
                    text={byId.get(outcome.correct_option_id)}
                    tone="ok"
                  />
                )}
                <p className="rwhy">{outcome.answer_explanation}</p>
              </div>
            </details>
          );
        })}
      </div>
    </section>
  );
}

interface LineProps {
  label: string;
  optionId: OptionId | null;
  text: string | undefined;
  tone: "ok" | "bad";
}

function RLine({ label, optionId, text, tone }: LineProps) {
  return (
    <div className="rline" data-tone={tone}>
      <span className="rline-label">{label}</span>
      {optionId && <span className="rline-id">{optionId}</span>}
      <span className="rline-text">{text}</span>
    </div>
  );
}

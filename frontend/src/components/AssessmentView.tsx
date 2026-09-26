import type { LearnerAssessment, OptionId } from "../api/types";
import { answeredCount } from "../lib/submission";

/**
 * The whole question set, answered and submitted together.
 *
 * Together, not one at a time: the backend records one learning attempt
 * per submission, so sending five answers separately would log five
 * attempts for one sitting and let the length of the question set drive
 * the learner's mastery estimate.
 *
 * Nothing is marked here. The browser was never sent a correct answer to
 * mark against — that is the whole point of the assessment handle — so
 * the only thing this component knows is what the learner picked.
 */

interface Props {
  assessment: LearnerAssessment;
  /** Question number -> chosen option, for the questions answered so far. */
  answers: Record<number, OptionId>;
  onSelect: (number: number, option: OptionId) => void;
  onSubmit: () => void;
  busy: boolean;
}

export function AssessmentView({
  assessment,
  answers,
  onSelect,
  onSubmit,
  busy,
}: Props) {
  const questions = assessment.questions;
  const total = questions.length;
  const answered = answeredCount(assessment, answers);
  const complete = answered === total;

  if (total === 0) {
    return (
      <section className="appear">
        <p className="eyebrow">Check your understanding</p>
        <p className="muted">Mentor didn't produce any questions this time.</p>
      </section>
    );
  }

  return (
    <section className="appear">
      <p className="eyebrow">Check your understanding</p>

      <div className="quiz-progress">
        <span className="quiz-count">
          {answered} of {total} answered
        </span>
        <div className="quiz-bar" aria-hidden="true">
          <div
            className="quiz-bar-fill"
            style={{ width: `${(answered / total) * 100}%` }}
          />
        </div>
      </div>

      <div className="quiz">
        {questions.map((question) => {
          const chosen = answers[question.number];
          return (
            <fieldset key={question.number} className="qcard">
              <legend className="sr-only">
                Question {question.number} of {total}
              </legend>

              <div className="qcard-head">
                <span className="qnum">
                  Question {question.number}
                  <span className="qnum-of"> / {total}</span>
                </span>
                <span className="badge">{question.type}</span>
              </div>

              <p className="question-text">{question.question}</p>

              <div className="options">
                {question.options.map((option) => (
                  <label
                    key={option.id}
                    className="option"
                    data-chosen={chosen === option.id}
                  >
                    <input
                      type="radio"
                      name={`q-${question.number}`}
                      value={option.id}
                      checked={chosen === option.id}
                      onChange={() => onSelect(question.number, option.id)}
                      disabled={busy}
                    />
                    <span className="option-id">{option.id}</span>
                    <span className="option-text">{option.text}</span>
                  </label>
                ))}
              </div>
            </fieldset>
          );
        })}
      </div>

      <div className="submit-row">
        <button
          type="button"
          className="btn btn-primary"
          onClick={onSubmit}
          disabled={!complete || busy}
        >
          {busy ? "Marking…" : "Submit assessment"}
        </button>
        {!complete && (
          <span className="hint">
            {total - answered} question{total - answered === 1 ? "" : "s"} left
            to answer.
          </span>
        )}
      </div>
    </section>
  );
}

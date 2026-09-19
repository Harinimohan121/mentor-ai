import type { Assessment } from "../api/types";

/**
 * Asks the learner one question and collects one written answer.
 *
 * One, not all of them: /learn/respond grades a single question per
 * call, and each call records an attempt and moves the learner's mastery
 * estimate. Submitting three answers would log three attempts for one
 * sitting. The rest of the set is shown greyed out so the learner can
 * see what Mentor may follow up with.
 *
 * Nothing is graded here. misconception_target is present on the
 * question object and is deliberately never rendered — showing it would
 * tell the learner the answer.
 */

interface Props {
  assessment: Assessment;
  answer: string;
  onAnswerChange: (value: string) => void;
  onSubmit: () => void;
  busy: boolean;
}

export function AssessmentView({
  assessment,
  answer,
  onAnswerChange,
  onSubmit,
  busy,
}: Props) {
  const [question, ...upcoming] = assessment.questions;

  if (!question) {
    return (
      <section className="appear">
        <p className="eyebrow">Check your understanding</p>
        <p className="muted">Mentor didn't produce a question this time.</p>
      </section>
    );
  }

  const ready = answer.trim().length > 0;

  return (
    <section className="appear">
      <p className="eyebrow">Check your understanding</p>
      <div className="panel assessment">
        <div>
          <div className="question-head">
            <h3>Question</h3>
            <span className="badge">{question.type}</span>
          </div>
          <p className="question-text">{question.question}</p>
        </div>

        <div className="field">
          <label htmlFor="answer">Your answer</label>
          <textarea
            id="answer"
            className="textarea"
            value={answer}
            onChange={(event) => onAnswerChange(event.target.value)}
            placeholder="Explain it in your own words..."
            disabled={busy}
          />
        </div>

        <div className="submit-row">
          <button
            type="button"
            className="btn btn-primary"
            onClick={onSubmit}
            disabled={!ready || busy}
          >
            {busy ? "Evaluating…" : "Submit answer"}
          </button>
          {!ready && (
            <span className="hint">Write an answer to continue.</span>
          )}
        </div>

        {upcoming.length > 0 && (
          <div className="upcoming">
            <span className="hint">
              Mentor may follow up with these, depending on how you go:
            </span>
            <ul>
              {upcoming.map((item) => (
                <li key={item.question}>{item.question}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </section>
  );
}

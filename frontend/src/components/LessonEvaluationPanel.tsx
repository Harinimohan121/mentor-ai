import { useState } from "react";
import { MentorApiError, evaluateLesson } from "../api/mentorApi";
import type { LessonEvaluation, VisualLesson } from "../api/types";

/**
 * Runs the backend's deterministic checks over the lesson on screen.
 *
 * A developer and demonstration surface, which is why it lives inside
 * the collapsed details panel and not in the learning flow. It posts
 * the lesson to /evaluation/lesson and shows what came back.
 *
 * There is no score here, and adding one would be wrong rather than
 * merely unnecessary. The backend deliberately produces named checks
 * instead of a number, because "five scenes and valid references"
 * cannot honestly be turned into 87/100. Nothing in this component
 * counts, averages, ranks or grades: it lists what the checks said.
 *
 * `passed` means nothing failed. Warnings are things worth a human's
 * attention that are not defects, and they do not make a report fail.
 */

const SEVERITY_LABEL = {
  pass: "pass",
  warn: "warn",
  fail: "fail",
} as const;

interface Props {
  lesson: VisualLesson | null;
  /** Distinguishes the original lesson from the adapted one in the UI. */
  label: string;
}

export function LessonEvaluationPanel({ lesson, label }: Props) {
  const [report, setReport] = useState<LessonEvaluation | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!lesson) {
    return (
      <p className="hint">
        No semantic lesson was returned for {label}, so there is nothing to
        check.
      </p>
    );
  }

  async function run() {
    if (!lesson || running) return;
    setRunning(true);
    setError(null);
    try {
      setReport(await evaluateLesson(lesson));
    } catch (caught) {
      setReport(null);
      setError(
        caught instanceof MentorApiError
          ? caught.message
          : "The evaluation checks couldn't be run.",
      );
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="evaluation">
      <div className="evaluation-head">
        <span className="dev-label">{label}</span>
        <button
          type="button"
          className="btn btn-secondary btn-small"
          onClick={run}
          disabled={running}
        >
          {running ? "Running checks…" : "Run structural checks"}
        </button>
      </div>

      {error && <p className="evaluation-error">{error}</p>}

      {report && (
        <div className="evaluation-report">
          <p className="evaluation-summary" data-passed={report.passed}>
            {report.summary}
          </p>

          <ul className="check-list">
            {report.checks.map((check) => (
              <li key={check.name} className="check" data-severity={check.severity}>
                <span className="check-severity">
                  {SEVERITY_LABEL[check.severity]}
                </span>
                <span className="check-name">{check.name}</span>
                {check.detail && (
                  <span className="check-detail">{check.detail}</span>
                )}
              </li>
            ))}
          </ul>

          {Object.keys(report.metrics).length > 0 && (
            <dl className="dev-grid">
              {Object.entries(report.metrics).map(([name, value]) => (
                <div key={name} className="dev-row">
                  <dt>{name}</dt>
                  <dd>{String(value)}</dd>
                </div>
              ))}
            </dl>
          )}
        </div>
      )}
    </div>
  );
}

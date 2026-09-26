import type { ReactNode } from "react";
import type { AdaptationOutcome, LearningSession } from "../api/types";
import { LessonEvaluationPanel } from "./LessonEvaluationPanel";
import type { LessonVideoState } from "./useLessonVideo";

/**
 * The machinery behind the lesson, for whoever is demonstrating it.
 *
 * Collapsed by default and never in the learner's way. A multi-agent
 * project has to be able to show that the adaptation is real rather
 * than decorative, and that means showing the identifiers and the
 * before/after values the backend actually returned.
 *
 * What is deliberately absent, and must stay absent: API keys, prompts,
 * raw model responses, filesystem paths, access tokens, the database
 * URL, and any assessment answer the learner has not yet committed.
 * None of those are in the payloads this reads — the backend does not
 * send them — and nothing here goes looking for them.
 *
 * The user id IS shown, because it is what every row is keyed by and a
 * demonstration of per-user persistence is not much of one without it.
 * It is an opaque identifier, not a credential: holding it grants
 * nothing, since the backend authorizes on the token's signature.
 *
 * `targeted_misconception` and `active_misconceptions_before` are here
 * and nowhere else. The backend marks them INTERNAL, so they are
 * inspection data for a developer rather than something a learner is
 * told about themselves.
 */

interface Props {
  /** The authenticated user's id — the key every row is stored under. */
  userId: string | null;
  account: string | null;
  session: LearningSession;
  outcome: AdaptationOutcome | null;
  sessionVideo: LessonVideoState;
  adaptedVideo: LessonVideoState;
  /** X-Correlation-Id from the most recent response, if the server sent one. */
  correlationId: string | null;
}

export function DemoDetails({
  userId,
  account,
  session,
  outcome,
  sessionVideo,
  adaptedVideo,
  correlationId,
}: Props) {
  const trace = outcome?.trace ?? null;
  const progress = outcome
    ? outcome.learner.concept_progress[session.concept.concept_id]
    : undefined;

  return (
    <details className="dev">
      <summary className="dev-summary">
        Details
        <span className="dev-summary-hint">
          identifiers, adaptation trace and structural checks
        </span>
      </summary>

      <div className="dev-body">
        <Group title="Session">
          <Row label="user_id" value={userId} mono />
          <Row label="account" value={account} />
          <Row label="concept_id" value={session.concept.concept_id} mono />
          <Row label="assessment_id" value={session.assessment.assessment_id} mono />
          <Row label="correlation_id" value={correlationId} mono />
          <Row label="explanation_style" value={session.plan.explanation_style} />
        </Group>

        <Group title="Video jobs">
          <Row label="lesson job_id" value={sessionVideo.video?.job_id ?? null} mono />
          <Row label="lesson status" value={sessionVideo.video?.status ?? null} />
          <Row
            label="lesson stalled"
            value={sessionVideo.stalled ?? (sessionVideo.waiting ? "no (waiting)" : "no")}
          />
          {adaptedVideo.video && (
            <>
              <Row label="adapted job_id" value={adaptedVideo.video.job_id} mono />
              <Row label="adapted status" value={adaptedVideo.video.status} />
            </>
          )}
        </Group>

        {outcome && (
          <Group title="Adaptation">
            <Row label="action" value={outcome.decision.action} />
            <Row label="reason" value={outcome.decision.reason} />
            <Row label="next_lesson.status" value={outcome.next_lesson?.status ?? null} />
            <Row label="next_lesson.reason" value={outcome.next_lesson?.reason ?? null} />
            <Row label="difficulty" value={trace?.difficulty ?? null} />
            <Row
              label="explanation style"
              value={change(
                trace?.previous_explanation_style,
                trace?.next_explanation_style,
              )}
            />
            <Row
              label="mastery"
              value={change(
                format(trace?.mastery_before),
                format(trace?.mastery_after),
              )}
            />
            <Row label="attempts" value={progress ? String(progress.attempts) : null} />
            <Row
              label="targeted_misconception"
              value={trace?.targeted_misconception ?? null}
            />
            <Row
              label="active_misconceptions_before"
              value={
                trace?.active_misconceptions_before.length
                  ? trace.active_misconceptions_before.join(" · ")
                  : null
              }
            />
          </Group>
        )}

        <div className="dev-group">
          <p className="dev-title">Lesson checks</p>
          <LessonEvaluationPanel
            lesson={session.visual_lesson}
            label="This lesson"
          />
          {outcome?.next_visual_lesson && (
            <LessonEvaluationPanel
              lesson={outcome.next_visual_lesson}
              label="Adapted lesson"
            />
          )}
        </div>
      </div>
    </details>
  );
}

/** "a → b" when both sides are known and differ; otherwise whichever is. */
function change(
  before: string | null | undefined,
  after: string | null | undefined,
): string | null {
  if (before && after) return before === after ? before : `${before} → ${after}`;
  return after ?? before ?? null;
}

function format(value: number | null | undefined): string | null {
  return value === null || value === undefined ? null : value.toFixed(2);
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="dev-group">
      <p className="dev-title">{title}</p>
      <dl className="dev-grid">{children}</dl>
    </div>
  );
}

function Row({
  label,
  value,
  mono = false,
}: {
  label: string;
  value: string | null;
  mono?: boolean;
}) {
  if (!value) return null;
  return (
    <div className="dev-row">
      <dt>{label}</dt>
      <dd data-mono={mono}>{value}</dd>
    </div>
  );
}

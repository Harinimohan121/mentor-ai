/**
 * Turning what the learner ticked into one submission.
 *
 * One sitting is one attempt. Every question goes in a single request,
 * answered or not: the backend records exactly one attempt per
 * submission, so splitting them would log five attempts for one sitting
 * and let the length of the question set drive the mastery estimate.
 *
 * An unanswered question is sent as null rather than omitted. Both are
 * treated the same way by the backend, but sending it explicitly means
 * the request says what the learner actually did.
 */

import type { LearnerAssessment, OptionId, SubmittedAnswer } from "../api/types";

export function buildAnswers(
  assessment: LearnerAssessment,
  chosen: Record<number, OptionId>,
): SubmittedAnswer[] {
  return assessment.questions.map((question) => ({
    number: question.number,
    selected_option_id: chosen[question.number] ?? null,
  }));
}

/** How many of the questions have an option ticked. */
export function answeredCount(
  assessment: LearnerAssessment,
  chosen: Record<number, OptionId>,
): number {
  return assessment.questions.filter(
    (question) => chosen[question.number] !== undefined,
  ).length;
}

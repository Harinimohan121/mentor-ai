/**
 * Reading what the backend said happened after an attempt.
 *
 * Pure functions over an AdaptationOutcome. They decide nothing about
 * teaching — every value returned here came out of the response — but
 * they are where the three-way distinction the backend draws is turned
 * into something a component can switch on.
 *
 * The distinction matters enough to be worth stating: a null
 * `next_visual_explanation` means one of two completely different
 * things. Either the decision called for no further lesson, which is
 * fine and often good news, or one was called for and could not be
 * built, which is a failure the learner should be told about honestly.
 * Rendering those as the same empty space is the bug this module exists
 * to prevent.
 */

import type {
  AdaptationOutcome,
  LessonVideo,
  NextLessonStatus,
  VisualExplanation,
} from "../api/types";

export type NextLessonView =
  | {
      kind: "generated";
      explanation: VisualExplanation;
      video: LessonVideo | null;
      /** True when the decision asked for a harder treatment, not a retry. */
      harder: boolean;
    }
  | { kind: "not_required" }
  | { kind: "unavailable"; reason: string };

/**
 * What a learner is told if the backend reported 'unavailable' without
 * a reason of its own. It always sends one; this only exists so the
 * component never has to render an empty explanation.
 */
export const FALLBACK_UNAVAILABLE =
  "Your answers were marked and saved, but Mentor could not prepare the " +
  "next explanation just now. You can try this concept again.";

/**
 * Which of the three states this outcome is in.
 *
 * `next_lesson.status` is authoritative and is used as sent. The
 * fallback covers only the case where the field is missing entirely —
 * an older backend — and infers the answer from what did arrive rather
 * than guessing.
 */
export function nextLessonStatus(outcome: AdaptationOutcome): NextLessonStatus {
  const declared = outcome.next_lesson?.status;
  if (declared) return declared;
  return outcome.next_visual_explanation ? "generated" : "not_required";
}

export function nextLessonView(outcome: AdaptationOutcome): NextLessonView {
  const status = nextLessonStatus(outcome);

  if (status === "unavailable") {
    return {
      kind: "unavailable",
      reason: outcome.next_lesson?.reason ?? FALLBACK_UNAVAILABLE,
    };
  }

  if (status === "generated") {
    // 'generated' without a lesson attached would be a contradiction.
    // Treated as unavailable rather than rendered as an empty section,
    // because the honest thing to say is that the lesson is missing.
    if (!outcome.next_visual_explanation) {
      return { kind: "unavailable", reason: FALLBACK_UNAVAILABLE };
    }
    return {
      kind: "generated",
      explanation: outcome.next_visual_explanation,
      video: outcome.next_video,
      harder: outcome.decision.action === "increase_difficulty",
    };
  }

  return { kind: "not_required" };
}

/**
 * One factual line about how the next lesson differs from the last.
 *
 * Every note is built from a field the backend actually sent, and a
 * note is omitted rather than softened when its field is absent. There
 * is no phrasing here that asserts anything Mentor did not report.
 *
 * `targeted_misconception` and `active_misconceptions_before` are
 * deliberately not among these. The backend marks them INTERNAL, and
 * telling a learner "you hold misconception X" is both presumptuous and
 * unnecessary when the next lesson is already built to address it. They
 * appear in the collapsed developer panel instead.
 */
export interface AdaptationNote {
  label: string;
  text: string;
}

export function adaptationNotes(outcome: AdaptationOutcome): AdaptationNote[] {
  const notes: AdaptationNote[] = [];
  const trace = outcome.trace;

  notes.push({
    label: "What your answers showed",
    text: UNDERSTANDING_PHRASE[outcome.result.understanding],
  });

  const before = trace?.previous_explanation_style;
  const after = trace?.next_explanation_style;
  if (before && after && before.toLowerCase() !== after.toLowerCase()) {
    notes.push({
      label: "How Mentor changed its approach",
      text: `Taught as ${before} last time; now taught as ${after}.`,
    });
  } else if (after) {
    notes.push({
      label: "How the next lesson is taught",
      text: `Taught as ${after}.`,
    });
  }

  if (trace?.difficulty) {
    notes.push({
      label: "Level of the next lesson",
      text: trace.difficulty,
    });
  }

  return notes;
}

/**
 * How each understanding reads in plain language.
 *
 * A restatement of the backend's own classification, not a second
 * judgement: the browser never decides which of the three applies.
 */
const UNDERSTANDING_PHRASE = {
  struggling: "The core idea hasn't settled yet.",
  partial: "Parts of this are solid, and parts are not yet.",
  mastered: "Your answers held up across the question set.",
} as const;

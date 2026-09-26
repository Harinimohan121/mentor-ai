/**
 * The adaptive loop, as a sequence you can read down the page.
 *
 * Mentor's point is that one attempt changes the next lesson, and that
 * is hard to see when the evidence is spread across four sections. This
 * flattens it into concept → assessment → understanding → adaptation →
 * next lesson.
 *
 * Every value comes from the response. Nothing here is a template with
 * a concept name dropped into it, and a step is left out when the data
 * behind it is absent rather than filled with a plausible default.
 */

import type { AdaptationAction, AdaptationOutcome, ConceptAnalysis } from "../api/types";
// Explicit extension: these modules are also loaded directly by Node's
// test runner, which does not guess one. Vite resolves it unchanged.
import { nextLessonStatus } from "./nextLesson.ts";

export type JourneyTone = "neutral" | "ok" | "warn" | "bad";

export interface JourneyStep {
  label: string;
  value: string;
  tone: JourneyTone;
}

/** The learner-facing name of each decision. The action itself is the backend's. */
const ACTION_LABEL: Record<AdaptationAction, string> = {
  re_explain: "Re-explain",
  increase_difficulty: "Increase difficulty",
  move_to_next: "Move on",
  reassess: "Reassess",
};

const UNDERSTANDING_TONE = {
  struggling: "bad",
  partial: "warn",
  mastered: "ok",
} as const;

export function journeySteps(
  concept: ConceptAnalysis,
  outcome: AdaptationOutcome,
): JourneyStep[] {
  const { review, result, decision, trace } = outcome;

  const steps: JourneyStep[] = [
    { label: "Concept", value: concept.concept, tone: "neutral" },
    {
      label: "Assessment",
      value: `${review.correct_count} / ${review.total_questions}`,
      tone: UNDERSTANDING_TONE[result.understanding],
    },
    {
      label: "Understanding",
      value: result.understanding,
      tone: UNDERSTANDING_TONE[result.understanding],
    },
    {
      label: "Adaptation",
      value: ACTION_LABEL[decision.action],
      tone: "neutral",
    },
  ];

  // Only claimed when the two styles genuinely differ. "Strategy
  // changed" beside two identical styles would be a claim the response
  // does not support.
  const before = trace?.previous_explanation_style;
  const after = trace?.next_explanation_style;
  if (before && after && before.toLowerCase() !== after.toLowerCase()) {
    steps.push({
      label: "Strategy changed",
      value: `${before} → ${after}`,
      tone: "neutral",
    });
  }

  const status = nextLessonStatus(outcome);
  if (status === "generated") {
    steps.push({
      label: "Next lesson",
      value: trace?.next_lesson_title
        ?? outcome.next_visual_explanation?.title
        ?? "A new personalized lesson",
      tone: "ok",
    });
  } else if (status === "unavailable") {
    steps.push({
      label: "Next lesson",
      value: "Could not be prepared",
      tone: "warn",
    });
  } else {
    steps.push({
      label: "Next lesson",
      value: "None needed for this concept",
      tone: "neutral",
    });
  }

  return steps;
}

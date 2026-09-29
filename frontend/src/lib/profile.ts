/**
 * How the profile page states a learner's progress.
 *
 * The number is the learner model's mastery estimate — a blend of their
 * assessment scores on the concept, weighted toward the most recent —
 * shown as a percentage. It is not completion, and not a claim about
 * what they know; the page says what it is next to the numbers.
 */

import type { ProfileConcept } from "../api/types";

/** mastery_score × 100, rounded, and never outside 0–100. */
export function masteryPercent(score: number): number {
  if (!Number.isFinite(score)) return 0;
  return Math.round(Math.min(1, Math.max(0, score)) * 100);
}

export function attemptsLabel(attempts: number): string {
  return attempts === 1 ? "1 assessment" : `${attempts} assessments`;
}

/**
 * Only concepts with evidence behind them.
 *
 * The backend already leaves out concepts never assessed; this holds
 * the page to the same rule, so a record with no attempts can never be
 * drawn as a 0% bar that looks like a failed test.
 */
export function studiedConcepts(concepts: ProfileConcept[]): ProfileConcept[] {
  return concepts.filter((concept) => concept.attempts > 0);
}

import type { AdaptationOutcome, ConceptAnalysis } from "../api/types";
import { journeySteps } from "../lib/journey";

/**
 * The adaptive loop in one glance: concept, attempt, reading, decision,
 * what came of it.
 *
 * Mentor's whole claim is that one attempt changes the next lesson, and
 * that is genuinely hard to see when the evidence is spread across four
 * sections of a long page. Every row is generated from the response —
 * there is no worked example baked in here, and no concept is named in
 * this file.
 */

interface Props {
  concept: ConceptAnalysis;
  outcome: AdaptationOutcome;
}

export function LearningJourney({ concept, outcome }: Props) {
  const steps = journeySteps(concept, outcome);

  return (
    <section className="appear">
      <p className="eyebrow">Your learning journey</p>
      <ol className="journey">
        {steps.map((step) => (
          <li key={step.label} className="journey-step" data-tone={step.tone}>
            <span className="journey-label">{step.label}</span>
            <span className="journey-value">{step.value}</span>
          </li>
        ))}
      </ol>
    </section>
  );
}

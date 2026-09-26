/**
 * The demonstration view has to be generated, not illustrated.
 *
 * A "Learning Journey" that is really a template with a concept name
 * dropped into it would show the same thing whatever the backend said,
 * which is precisely the claim it is there to support. These tests hold
 * it to the response.
 */

import assert from "node:assert/strict";
import test from "node:test";

import { journeySteps } from "../lib/journey.ts";
import { makeConcept, makeOutcome, makeTrace } from "./fixtures.ts";

function valueOf(
  steps: ReturnType<typeof journeySteps>,
  label: string,
): string | undefined {
  return steps.find((step) => step.label === label)?.value;
}

test("every row comes from the response, including the concept name", () => {
  const concept = makeConcept({ concept: "Topological Sort" });
  const steps = journeySteps(concept, makeOutcome({}, { correct: 1, total: 5 }));

  assert.equal(valueOf(steps, "Concept"), "Topological Sort");
  assert.equal(valueOf(steps, "Assessment"), "1 / 5");
  assert.equal(valueOf(steps, "Understanding"), "struggling");
  assert.equal(valueOf(steps, "Adaptation"), "Re-explain");
});

test("the tally follows the backend's counts, not a recomputed score", () => {
  const steps = journeySteps(
    makeConcept(),
    makeOutcome({}, { correct: 3, total: 4, understanding: "partial" }),
  );

  assert.equal(valueOf(steps, "Assessment"), "3 / 4");
  assert.equal(valueOf(steps, "Understanding"), "partial");
});

test("'Strategy changed' appears only when the two styles differ", () => {
  const changed = journeySteps(makeConcept(), makeOutcome());
  assert.equal(
    valueOf(changed, "Strategy changed"),
    "example-driven and visual → analogy-based",
  );

  const unchanged = journeySteps(
    makeConcept(),
    makeOutcome({
      trace: makeTrace({
        previous_explanation_style: "visual",
        next_explanation_style: "visual",
      }),
    }),
  );
  assert.equal(valueOf(unchanged, "Strategy changed"), undefined);

  const untraced = journeySteps(makeConcept(), makeOutcome({ trace: null }));
  assert.equal(valueOf(untraced, "Strategy changed"), undefined);
});

test("the last row says something different for each of the three states", () => {
  const generated = valueOf(journeySteps(makeConcept(), makeOutcome()), "Next lesson");

  const notRequired = valueOf(
    journeySteps(
      makeConcept(),
      makeOutcome({
        next_visual_explanation: null,
        next_video: null,
        next_lesson: { status: "not_required", reason: null },
      }),
    ),
    "Next lesson",
  );

  const unavailable = valueOf(
    journeySteps(
      makeConcept(),
      makeOutcome({
        next_visual_explanation: null,
        next_video: null,
        next_lesson: { status: "unavailable", reason: null },
      }),
    ),
    "Next lesson",
  );

  assert.equal(generated, "Pigeonholes: another way in");
  assert.notEqual(notRequired, unavailable);
  assert.notEqual(generated, unavailable);
});

test("understanding drives the tone, so colour is never the only signal", () => {
  const struggling = journeySteps(makeConcept(), makeOutcome());
  const mastered = journeySteps(
    makeConcept(),
    makeOutcome({}, { correct: 5, total: 5, understanding: "mastered" }),
  );

  assert.equal(
    struggling.find((step) => step.label === "Understanding")?.tone,
    "bad",
  );
  assert.equal(
    mastered.find((step) => step.label === "Understanding")?.tone,
    "ok",
  );
  // The word itself is in the row either way.
  assert.equal(valueOf(mastered, "Understanding"), "mastered");
});

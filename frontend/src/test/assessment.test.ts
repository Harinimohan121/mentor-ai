/**
 * What is submitted, and what the browser was never given.
 *
 * Two separate concerns, tested together because they are two halves of
 * the same rule: the browser holds the learner's selections and nothing
 * else. It cannot mark, because it has no key to mark against.
 */

import assert from "node:assert/strict";
import test from "node:test";

import { answeredCount, buildAnswers } from "../lib/submission.ts";
import { makeAssessment, makeOutcome } from "./fixtures.ts";

test("one submission carries every question, in order", () => {
  const assessment = makeAssessment(5);
  const answers = buildAnswers(assessment, { 1: "A", 2: "C", 3: "B", 4: "D", 5: "A" });

  assert.equal(answers.length, 5);
  assert.deepEqual(
    answers.map((answer) => answer.number),
    [1, 2, 3, 4, 5],
  );
  assert.deepEqual(
    answers.map((answer) => answer.selected_option_id),
    ["A", "C", "B", "D", "A"],
  );
});

test("an unanswered question is sent as null rather than dropped", () => {
  // Dropping it would be the browser deciding a skipped question does
  // not count. It does: the backend marks it wrong on purpose, so that
  // answering only the easy one cannot score 1.0.
  const answers = buildAnswers(makeAssessment(3), { 2: "B" });

  assert.equal(answers.length, 3);
  assert.deepEqual(
    answers.map((answer) => answer.selected_option_id),
    [null, "B", null],
  );
});

test("a shorter question set works the same way", () => {
  // The backend caps at five and refuses fewer than two; nothing in the
  // browser should assume any particular number.
  assert.equal(buildAnswers(makeAssessment(2), { 1: "A", 2: "B" }).length, 2);
  assert.equal(buildAnswers(makeAssessment(4), {}).length, 4);
});

test("progress counts only questions with an option ticked", () => {
  const assessment = makeAssessment(5);
  assert.equal(answeredCount(assessment, {}), 0);
  assert.equal(answeredCount(assessment, { 1: "A", 4: "D" }), 2);
  assert.equal(
    answeredCount(assessment, { 1: "A", 2: "A", 3: "A", 4: "A", 5: "A" }),
    5,
  );
});

/** Anything that would give an answer away before the learner commits. */
const FORBIDDEN = [
  "correct_option_id",
  "answer_explanation",
  "misconception_target",
];

function keysAnywhere(value: unknown, found: Set<string> = new Set()): Set<string> {
  if (Array.isArray(value)) {
    for (const entry of value) keysAnywhere(entry, found);
  } else if (value && typeof value === "object") {
    for (const [key, entry] of Object.entries(value)) {
      found.add(key);
      keysAnywhere(entry, found);
    }
  }
  return found;
}

test("the question set the learner answers carries no answer key", () => {
  const keys = keysAnywhere(makeAssessment(5));

  for (const forbidden of FORBIDDEN) {
    assert.ok(
      !keys.has(forbidden),
      `${forbidden} must never reach the browser before submission`,
    );
  }
  // The handle is what stands in for the key.
  assert.ok(keys.has("assessment_id"));
});

test("the key does arrive afterwards, in the review", () => {
  // Showing the right answer once the learner has committed is teaching,
  // not giving the game away — so its absence above is a real property
  // of the pre-submission payload rather than an accident of fixtures.
  const keys = keysAnywhere(makeOutcome().review);

  assert.ok(keys.has("correct_option_id"));
  assert.ok(keys.has("answer_explanation"));
  // Except this one, which the backend keeps internal even after marking.
  assert.ok(!keys.has("misconception_target"));
});

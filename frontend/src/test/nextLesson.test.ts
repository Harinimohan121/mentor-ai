/**
 * The three-way distinction, which is the whole point of Phase H.
 *
 * `next_visual_explanation` is null in two completely different
 * situations, and the bug these tests exist to prevent is rendering
 * them as the same empty space. "No further lesson was needed" is good
 * news. "A lesson was needed and could not be built" is a failure the
 * learner is owed an account of.
 */

import assert from "node:assert/strict";
import test from "node:test";

import {
  FALLBACK_UNAVAILABLE,
  adaptationNotes,
  nextLessonStatus,
  nextLessonView,
} from "../lib/nextLesson.ts";
import { makeOutcome, makeTrace, makeVideo } from "./fixtures.ts";

test("a generated lesson carries its explanation and its own video job", () => {
  const view = nextLessonView(makeOutcome());

  assert.equal(view.kind, "generated");
  if (view.kind !== "generated") return;
  assert.equal(view.explanation.title, "Buckets and keys");
  assert.equal(view.video?.job_id, makeVideo().job_id);
  assert.equal(view.harder, false);
});

test("increase_difficulty is marked as the harder lesson, not a retry", () => {
  const view = nextLessonView(
    makeOutcome({
      decision: {
        action: "increase_difficulty",
        reason: "Every answer was right.",
        target_misconception: null,
        new_explanation_style: null,
        difficulty: "advanced",
      },
    }),
  );

  assert.equal(view.kind, "generated");
  if (view.kind !== "generated") return;
  assert.equal(view.harder, true);
});

test("not_required is its own state, with no lesson and no failure", () => {
  const view = nextLessonView(
    makeOutcome({
      next_visual_explanation: null,
      next_video: null,
      next_lesson: { status: "not_required", reason: null },
    }),
  );

  assert.equal(view.kind, "not_required");
});

test("unavailable reports the backend's own learner-safe sentence", () => {
  const reason =
    "Your answers were marked and saved, but Mentor could not prepare " +
    "the next explanation just now.";
  const view = nextLessonView(
    makeOutcome({
      next_visual_explanation: null,
      next_video: null,
      next_lesson: { status: "unavailable", reason },
    }),
  );

  assert.equal(view.kind, "unavailable");
  if (view.kind !== "unavailable") return;
  assert.equal(view.reason, reason);
});

test("unavailable and not_required never collapse into each other", () => {
  const shared = { next_visual_explanation: null, next_video: null };

  const missing = nextLessonView(
    makeOutcome({ ...shared, next_lesson: { status: "unavailable", reason: null } }),
  );
  const notNeeded = nextLessonView(
    makeOutcome({ ...shared, next_lesson: { status: "not_required", reason: null } }),
  );

  // Same null lesson, same null video: only next_lesson.status separates
  // them, and it has to be enough.
  assert.notEqual(missing.kind, notNeeded.kind);
  assert.equal(missing.kind, "unavailable");
  assert.equal(notNeeded.kind, "not_required");
});

test("unavailable without a reason still says something to the learner", () => {
  const view = nextLessonView(
    makeOutcome({
      next_visual_explanation: null,
      next_video: null,
      next_lesson: { status: "unavailable", reason: null },
    }),
  );

  assert.equal(view.kind, "unavailable");
  if (view.kind !== "unavailable") return;
  assert.equal(view.reason, FALLBACK_UNAVAILABLE);
});

test("'generated' with no lesson attached is reported as unavailable", () => {
  // A contradiction the backend does not produce. If it ever did, an
  // empty section headed "Mentor's next explanation" would be the worst
  // possible rendering of it.
  const view = nextLessonView(
    makeOutcome({
      next_visual_explanation: null,
      next_lesson: { status: "generated", reason: null },
    }),
  );

  assert.equal(view.kind, "unavailable");
});

test("a response with no next_lesson field at all is still readable", () => {
  const outcome = makeOutcome();
  // Simulates an older backend, which is the only way this field is
  // absent — it has a default on the model.
  delete (outcome as Partial<typeof outcome>).next_lesson;

  assert.equal(nextLessonStatus(outcome), "generated");
  assert.equal(nextLessonView(outcome).kind, "generated");
});

test("a style change is reported only when the styles actually differ", () => {
  const changed = adaptationNotes(makeOutcome());
  assert.ok(
    changed.some((note) => note.text.includes("example-driven and visual")),
    "the previous style should be named when it changed",
  );
  assert.ok(changed.some((note) => note.text.includes("analogy-based")));

  const same = adaptationNotes(
    makeOutcome({
      trace: makeTrace({
        previous_explanation_style: "analogy-based",
        next_explanation_style: "analogy-based",
      }),
    }),
  );
  assert.ok(
    !same.some((note) => note.label === "How Mentor changed its approach"),
    "an unchanged style must not be reported as a change",
  );
});

test("the learner-facing notes never name the targeted misconception", () => {
  // The backend marks it INTERNAL. It belongs in the developer panel,
  // not in text addressed to the person who holds it.
  const misconception = makeTrace().targeted_misconception ?? "";
  assert.notEqual(misconception, "");

  for (const note of adaptationNotes(makeOutcome())) {
    assert.ok(
      !note.text.includes(misconception),
      `note "${note.label}" leaked the internal misconception`,
    );
  }
});

test("notes survive an outcome with no trace at all", () => {
  const notes = adaptationNotes(makeOutcome({ trace: null }));
  assert.ok(notes.length > 0, "the understanding is always reportable");
});

/**
 * A poller that never stops is worse than no poller.
 *
 * These are the rules that keep it honest: stop on a settled job, stop
 * on a job that will never exist, tolerate a blip but not an outage, and
 * give up eventually rather than asking forever.
 */

import assert from "node:assert/strict";
import test from "node:test";

import {
  GIVE_UP_AFTER_MS,
  MAX_CONSECUTIVE_FAILURES,
  STALL_MESSAGE,
  applyPoll,
  canResume,
  isSettled,
  shouldPoll,
  timedOut,
} from "../lib/videoPolling.ts";
import { makeVideo } from "./fixtures.ts";

test("polling continues while the backend is still working", () => {
  assert.equal(shouldPoll(makeVideo({ status: "queued" }), null), true);
  assert.equal(shouldPoll(makeVideo({ status: "rendering" }), null), true);
});

test("polling stops the moment a job settles", () => {
  const ready = makeVideo({ status: "ready", video_url: "/videos/x.mp4" });
  const failed = makeVideo({ status: "failed", error: "It did not render." });

  assert.equal(isSettled(ready), true);
  assert.equal(isSettled(failed), true);
  assert.equal(shouldPoll(ready, null), false);
  assert.equal(shouldPoll(failed, null), false);
});

test("there is nothing to poll when there is no job", () => {
  assert.equal(isSettled(null), false);
  assert.equal(shouldPoll(null, null), false);
});

test("polling stops once the browser has given up", () => {
  const queued = makeVideo({ status: "queued" });
  assert.equal(shouldPoll(queued, "timeout"), false);
  assert.equal(shouldPoll(queued, "unreachable"), false);
  assert.equal(shouldPoll(queued, "unknown"), false);
});

test("an answer from the server replaces the job and clears the failures", () => {
  const current = makeVideo({ status: "rendering" });
  const ready = makeVideo({
    status: "ready",
    video_url: "/videos/lesson.mp4",
    duration_seconds: 44.19,
    has_audio: true,
  });

  const outcome = applyPoll({ kind: "job", video: ready }, current, 3);

  assert.equal(outcome.video.status, "ready");
  assert.equal(outcome.video.video_url, "/videos/lesson.mp4");
  assert.equal(outcome.failures, 0);
  assert.equal(outcome.stalled, null);
});

test("a job the server has never heard of stops the wait immediately", () => {
  // It will never appear, so one 404 is all the evidence needed.
  const outcome = applyPoll({ kind: "unknown" }, makeVideo(), 0);

  assert.equal(outcome.stalled, "unknown");
  assert.equal(outcome.video.status, "queued", "the status must not be invented");
});

test("one unreachable poll is tolerated; a run of them is not", () => {
  const current = makeVideo({ status: "rendering" });

  let failures = 0;
  let stalled: string | null = null;
  for (let attempt = 0; attempt < MAX_CONSECUTIVE_FAILURES; attempt += 1) {
    const outcome = applyPoll({ kind: "unreachable" }, current, failures);
    failures = outcome.failures;
    stalled = outcome.stalled;
    if (attempt < MAX_CONSECUTIVE_FAILURES - 1) {
      assert.equal(stalled, null, `gave up after only ${attempt + 1} failure(s)`);
    }
  }

  assert.equal(stalled, "unreachable");
  assert.equal(failures, MAX_CONSECUTIVE_FAILURES);
});

test("a single success resets the run of failures", () => {
  const current = makeVideo({ status: "rendering" });

  const shaky = applyPoll({ kind: "unreachable" }, current, 2);
  assert.equal(shaky.failures, 3);

  const recovered = applyPoll({ kind: "job", video: current }, current, shaky.failures);
  assert.equal(recovered.failures, 0);
  assert.equal(recovered.stalled, null);
});

test("an unreachable server never invents a failed render", () => {
  // "We could not ask" and "the render failed" are different facts, and
  // the learner is told different things about them.
  const current = makeVideo({ status: "rendering" });
  const outcome = applyPoll({ kind: "unreachable" }, current, 0);

  assert.equal(outcome.video.status, "rendering");
  assert.equal(outcome.video.error, null);
});

test("the wait ends after the give-up window, and not before", () => {
  const started = 1_000_000;
  assert.equal(timedOut(started, started + GIVE_UP_AFTER_MS - 1), false);
  assert.equal(timedOut(started, started + GIVE_UP_AFTER_MS + 1), true);
});

test("resuming is offered only when the job might still be alive", () => {
  assert.equal(canResume("timeout"), true);
  assert.equal(canResume("unreachable"), true);
  // The server has no record of it; waiting longer cannot help.
  assert.equal(canResume("unknown"), false);
});

test("every stall has something to say to the learner", () => {
  for (const reason of ["timeout", "unreachable", "unknown"] as const) {
    assert.ok(STALL_MESSAGE[reason].length > 20);
    // No tracebacks, no paths, no provider names.
    assert.ok(!STALL_MESSAGE[reason].includes("/"));
  }
});

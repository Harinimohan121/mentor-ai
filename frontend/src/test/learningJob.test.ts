/**
 * Waiting for a lesson job: fast feedback, true progress, and no
 * resurrected results.
 *
 * The server here is a fake whose answers the test scripts in order, and
 * whose clock is a sleep that resolves immediately — so "the request
 * answered at once and the lesson arrived three polls later" is a fact
 * the test arranges, not a race.
 */

import assert from "node:assert/strict";
import test from "node:test";

import { MentorApiError } from "../api/mentorApi.ts";
import type { LearningJob, LearningSession, LearningStage } from "../api/types";
import { isCancellation } from "../lib/failures.ts";
import {
  INTERRUPTED_MESSAGE,
  MAX_POLL_FAILURES,
  STAGE_LABELS,
  prepareLesson,
  stageState,
} from "../lib/learningJob.ts";
import type { JobClient, LessonProgress } from "../lib/learningJob.ts";
import { RequestGate, guarded } from "../lib/requests.ts";
import { harness } from "./buildHarness.mjs";

type Harness = {
  renderLoading: () => string;
  renderLoadingAt: (progress: LessonProgress | null) => string;
};

const view = (await harness()) as Harness;

const SESSION = { concept: { concept: "Binary Search" } } as unknown as LearningSession;

function job(
  status: LearningJob["status"],
  stage: LearningStage | null = null,
  completed: LearningStage[] = [],
  extra: Partial<LearningJob> = {},
): LearningJob {
  return {
    job_id: "a".repeat(32),
    status,
    stage,
    stages_completed: completed,
    elapsed_seconds: 0,
    session: status === "ready" ? SESSION : null,
    failure: null,
    ...extra,
  };
}

/** A fake server answering from a script, recording what it was asked. */
function scripted(answers: Array<LearningJob | Error>, first: LearningJob = job("queued")) {
  const calls = { start: 0, poll: 0, cancel: [] as string[] };
  const client: JobClient = {
    async start() {
      calls.start += 1;
      return first;
    },
    async poll() {
      calls.poll += 1;
      const next = answers.shift();
      if (!next) throw new Error("the script ran out");
      if (next instanceof Error) throw next;
      return next;
    },
    cancel(jobId) {
      calls.cancel.push(jobId);
    },
    async sleep(_ms, signal) {
      if (signal.aborted) throw new MentorApiError("Request cancelled.", null, undefined, "CANCELLED", false);
    },
  };
  return { client, calls };
}

// ------------------------------------------------------------- the wait

test("the lesson arrives once the job is ready, with every stage reported", async () => {
  const { client, calls } = scripted([
    job("working", "analyzing"),
    job("working", "planning", ["analyzing", "explaining"]),
    job("ready", null, ["analyzing", "explaining", "planning", "visualizing", "assessing", "finishing"]),
  ]);
  const seen: LessonProgress[] = [];

  const session = await prepareLesson("binary search", new AbortController().signal,
    (p) => seen.push(p), client, 0);

  assert.equal(session, SESSION);
  assert.equal(calls.start, 1, "the lesson was requested more than once");
  assert.deepEqual(seen.map((p) => p.stage), [null, "analyzing", "planning", null]);
});

test("the first progress report comes from the job's first answer, not a timer", async () => {
  const { client } = scripted([job("ready")], job("working", "analyzing"));
  const seen: LessonProgress[] = [];
  await prepareLesson("x", new AbortController().signal, (p) => seen.push(p), client, 0);
  assert.equal(seen[0].stage, "analyzing");
});

test("a failed job surfaces the backend's code and retry advice", async () => {
  const { client } = scripted([
    job("failed", null, ["analyzing"], {
      failure: { code: "UPSTREAM_QUOTA", message: "Try again later.", retryable: false },
    }),
  ]);
  await assert.rejects(
    prepareLesson("x", new AbortController().signal, () => {}, client, 0),
    (error: MentorApiError) =>
      error.code === "UPSTREAM_QUOTA" && error.retryable === false
      && /later/.test(error.message),
  );
});

test("a job the server lost is reported as interrupted, and retryable", async () => {
  const { client } = scripted([new MentorApiError("No such learning job.", 404)]);
  await assert.rejects(
    prepareLesson("x", new AbortController().signal, () => {}, client, 0),
    (error: MentorApiError) => error.message === INTERRUPTED_MESSAGE && error.retryable === true,
  );
});

test("one dropped poll is survived; many are not", async () => {
  const blip = new MentorApiError("unreachable", null);
  const { client } = scripted([blip, job("ready")]);
  const session = await prepareLesson("x", new AbortController().signal, () => {}, client, 0);
  assert.equal(session, SESSION);

  const failing = scripted(Array.from({ length: MAX_POLL_FAILURES }, () => blip));
  await assert.rejects(
    prepareLesson("x", new AbortController().signal, () => {}, failing.client, 0),
  );
  assert.equal(failing.calls.poll, MAX_POLL_FAILURES);
});

test("a signed-out session stops the wait at once", async () => {
  const { client, calls } = scripted([new MentorApiError("signed out", 401)]);
  await assert.rejects(
    prepareLesson("x", new AbortController().signal, () => {}, client, 0),
    (error: MentorApiError) => error.status === 401,
  );
  assert.equal(calls.poll, 1);
});

// ------------------------------------------------------------ leaving

test("leaving tells the server to stop, once", async () => {
  const controller = new AbortController();
  let release!: () => void;
  const parked = new Promise<void>((resolve) => (release = resolve));
  const calls = { cancel: [] as string[] };
  const client: JobClient = {
    start: async () => job("working", "analyzing"),
    poll: async () => job("working", "analyzing"),
    cancel: (id) => void calls.cancel.push(id),
    sleep: (_ms, signal) =>
      new Promise((_, reject) => {
        signal.addEventListener("abort", () => {
          reject(new MentorApiError("Request cancelled.", null, undefined, "CANCELLED", false));
        });
        release();
      }),
  };

  const running = prepareLesson("x", controller.signal, () => {}, client, 0);
  await parked;
  controller.abort();

  await assert.rejects(running, (error) => isCancellation(error));
  assert.deepEqual(calls.cancel, ["a".repeat(32)]);
});

test("loading → Home → the old lesson finishing later changes nothing", async () => {
  // The stale-result rule, through the gate, with a job-shaped request.
  const gate = new RequestGate();
  let finish!: () => void;
  const late = new Promise<void>((resolve) => (finish = resolve));
  const progress: LessonProgress[] = [];

  const client: JobClient = {
    start: async () => job("working", "analyzing"),
    poll: async () => {
      await late;
      return job("ready");
    },
    cancel: () => {},
    sleep: async () => {},
  };

  const running = guarded(gate, (signal) =>
    prepareLesson("x", signal, (p) => { if (!signal.aborted) progress.push(p); }, client, 0));
  await Promise.resolve();
  gate.cancel(); // Home
  const reported = progress.length;
  finish();

  assert.deepEqual(await running, { status: "stale" });
  assert.equal(progress.length, reported, "progress from an abandoned lesson reached the screen");
});

test("a second lesson supersedes the first, whose result is dropped", async () => {
  const gate = new RequestGate();
  let finishFirst!: () => void;
  const firstLate = new Promise<void>((resolve) => (finishFirst = resolve));

  const slow: JobClient = {
    start: async () => job("working", "analyzing"),
    poll: async () => { await firstLate; return job("ready"); },
    cancel: () => {},
    sleep: async () => {},
  };
  const fast = scripted([job("ready")]);

  const first = guarded(gate, (signal) => prepareLesson("a", signal, () => {}, slow, 0));
  const second = guarded(gate, (signal) => prepareLesson("b", signal, () => {}, fast.client, 0));

  assert.equal((await second).status, "ok");
  finishFirst();
  assert.deepEqual(await first, { status: "stale" });
});

test("a double submit is refused while a lesson is being prepared", () => {
  const gate = new RequestGate();
  void guarded(gate, () => new Promise(() => {}));
  assert.equal(gate.pending, true, "App checks this before starting another");
});

// ------------------------------------------------------------ display

test("nothing is marked before the backend has reported anything", () => {
  for (const [stage] of STAGE_LABELS) assert.equal(stageState(stage, null), "pending");
  const markup = view.renderLoadingAt(null);
  assert.ok(!/data-state="done"/.test(markup));
  assert.ok(!/data-state="active"/.test(markup));
  assert.match(markup, /Starting…/);
});

test("stages are marked exactly as the backend reported them", () => {
  const progress: LessonProgress = { stage: "planning", completed: ["analyzing", "explaining"] };
  assert.equal(stageState("analyzing", progress), "done");
  assert.equal(stageState("explaining", progress), "done");
  assert.equal(stageState("planning", progress), "active");
  assert.equal(stageState("visualizing", progress), "pending");

  const markup = view.renderLoadingAt(progress);
  assert.equal((markup.match(/data-state="done"/g) ?? []).length, 2);
  assert.equal((markup.match(/data-state="active"/g) ?? []).length, 1);
  assert.match(markup, /aria-current="step"/);
  assert.ok(!/%/.test(markup), "a percentage was invented");
});

test("finalizing is its own stage, shown in progress only while it runs", () => {
  // Changed from the previous phase, where "finishing" was left off the
  // list and treated as marking everything done. It is a real stage the
  // backend reports, so it is now listed and shown like the others.
  const progress: LessonProgress = {
    stage: "finishing",
    completed: ["analyzing", "explaining", "planning", "visualizing", "assessing"],
  };
  for (const [stage] of STAGE_LABELS) {
    assert.equal(stageState(stage, progress), stage === "finishing" ? "active" : "done");
  }
  assert.match(view.renderLoadingAt(progress), /Finalizing your lesson/);
});

test("every stage the backend can report has a line on the screen", () => {
  const listed = STAGE_LABELS.map(([stage]) => stage);
  assert.deepEqual(listed,
    ["analyzing", "explaining", "planning", "visualizing", "assessing", "finishing"]);
});

test("the loading screen says what Mentor is doing and offers a way out", () => {
  const markup = view.renderLoadingAt({ stage: "analyzing", completed: [] });
  assert.match(markup, /Mentor is preparing your lesson/);
  assert.match(markup, /Analyzing your request/);
  assert.match(markup, /<button[^>]*type="button"[^>]*>Cancel/);
});

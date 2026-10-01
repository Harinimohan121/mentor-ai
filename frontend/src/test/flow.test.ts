/**
 * The whole learning flow, as far as it can be driven without a browser.
 *
 * Login → Home → request → loading → lesson → Text/Video → Back → Home →
 * Profile. App's handlers cannot be clicked under static rendering, so
 * each step is checked through the pieces those handlers are built from:
 * the request gate and the job poller (with a scripted server), the
 * navigation helpers, and the rendered views. What these do not show is
 * the real page in a real browser — that is reported separately.
 */

import assert from "node:assert/strict";
import test from "node:test";

import { MentorApiError } from "../api/mentorApi.ts";
import type { LearningJob, LearningSession } from "../api/types";
import { prepareLesson } from "../lib/learningJob.ts";
import type { JobClient } from "../lib/learningJob.ts";
import { backToLessonOptions, resumePoint, showsHome } from "../lib/navigation.ts";
import { RequestGate, guarded } from "../lib/requests.ts";
import { harness } from "./buildHarness.mjs";

type Load = { state: "ready"; profile: unknown };
type Harness = {
  renderModeChoice: (last: "text" | "visual" | null, answered: number, total: number) => string;
  renderProfileWithStart: (load: Load) => string;
};

const view = (await harness()) as Harness;

function session(name: string): LearningSession {
  return { concept: { concept: name } } as unknown as LearningSession;
}

/** A server whose jobs finish only when the test says so. */
function controllableServer() {
  const finishers = new Map<string, (s: LearningSession) => void>();
  const requests: string[] = [];
  let created = 0;
  const client: JobClient = {
    async start(prompt) {
      requests.push(prompt);
      created += 1;
      return {
        job_id: `job-${created}`, status: "working", stage: "analyzing",
        stages_completed: [], elapsed_seconds: 0, session: null, failure: null,
      } as LearningJob;
    },
    poll(jobId) {
      return new Promise((resolve) => {
        finishers.set(jobId, (s) =>
          resolve({
            job_id: jobId, status: "ready", stage: null, stages_completed: [],
            elapsed_seconds: 1, session: s, failure: null,
          } as LearningJob));
      });
    },
    cancel: () => {},
    sleep: async (_ms, signal) => {
      if (signal.aborted) throw new MentorApiError("Request cancelled.", null, undefined, "CANCELLED", false);
    },
  };
  return { client, finishers, requests };
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

// ------------------------------------------------- submit → Home → submit

test("submit, Home at once, submit again: the first lesson cannot land", async () => {
  const gate = new RequestGate();
  const server = controllableServer();

  const first = guarded(gate, (signal) => prepareLesson("binary search", signal, () => {}, server.client, 0));
  await tick();
  gate.cancel(); // Home, immediately

  const second = guarded(gate, (signal) => prepareLesson("heaps", signal, () => {}, server.client, 0));
  await tick();

  // The FIRST job finishes last-but-one, then the second.
  server.finishers.get("job-1")?.(session("Binary Search"));
  server.finishers.get("job-2")?.(session("Heaps"));

  assert.deepEqual(await first, { status: "stale" }, "the abandoned lesson was allowed to land");
  const landed = await second;
  assert.equal(landed.status, "ok");
  if (landed.status === "ok") assert.equal(landed.value.concept.concept, "Heaps");
  assert.deepEqual(server.requests, ["binary search", "heaps"]);
});

test("the abandoned first lesson cannot land even if it finishes after the second", async () => {
  const gate = new RequestGate();
  const server = controllableServer();

  const first = guarded(gate, (signal) => prepareLesson("a", signal, () => {}, server.client, 0));
  await tick();
  gate.cancel();
  const second = guarded(gate, (signal) => prepareLesson("b", signal, () => {}, server.client, 0));
  await tick();

  server.finishers.get("job-2")?.(session("B"));
  assert.equal((await second).status, "ok");
  server.finishers.get("job-1")?.(session("A"));
  assert.deepEqual(await first, { status: "stale" });
});

// ------------------------------------------------- lesson → video → back

test("Back from the video changes the view and nothing else", () => {
  const state = {
    mode: "visual" as const,
    lesson: session("Binary Search"),
    answers: { 1: "B" },
    video: { job_id: "v1", status: "ready" },
  };
  const back = backToLessonOptions(state);
  assert.equal(back.mode, null);
  assert.equal(back.lesson, state.lesson, "the lesson was replaced");
  assert.equal(back.video, state.video, "the video job was replaced");
  assert.equal(back.answers, state.answers, "answers were reset");
});

test("the choice after Back says where the learner was and what is kept", () => {
  const markup = view.renderModeChoice("visual", 2, 5);
  assert.match(markup, /Where you were/);
  assert.match(markup, /Your 2 of 5 answers so far are kept/);
  // Exactly one card carries the flag, and it is the video card.
  assert.equal((markup.match(/Where you were/g) ?? []).length, 1);
  const visualCard = markup.slice(markup.indexOf('data-mode="visual"'));
  assert.match(visualCard, /Where you were/);
});

test("a first visit to the choice shows neither", () => {
  const markup = view.renderModeChoice(null, 0, 5);
  assert.ok(!/Where you were/.test(markup));
  assert.match(markup, /answer the same questions afterwards/);
});

test("coming back to the video resumes it, unless it had finished", () => {
  assert.equal(resumePoint(42.5, 120), 42.5);
  assert.equal(resumePoint(0, 120), 0);
  assert.equal(resumePoint(119.6, 120), 0, "a finished video should start again");
  assert.equal(resumePoint(Number.NaN, 120), 0);
  assert.equal(resumePoint(10, Number.NaN), 10, "unknown duration still resumes");
});

// ------------------------------------------------- Home and Profile

test("Home is offered in the lesson, while loading, and on the profile", () => {
  assert.equal(showsHome("session"), true);
  assert.equal(showsHome("loading"), true);
  assert.equal(showsHome("input", true), true);
  assert.equal(showsHome("input"), false);
});

test("an empty profile offers a way to start learning", () => {
  const markup = view.renderProfileWithStart({
    state: "ready",
    profile: { email: "new@example.test", current_level: null, total_attempts: 0, concepts: [] },
  });
  assert.match(markup, /No learning progress yet\./);
  assert.match(markup, /<button[^>]*>Start a lesson<\/button>/);
});

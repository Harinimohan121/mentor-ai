/**
 * The profile page, and the way back from a lesson.
 *
 * The profile's numbers are the backend's; what is tested here is that
 * the page states them honestly — a percentage of the stored mastery
 * estimate, called what it is, with no bar for a concept never studied —
 * and that it asks for them the right way: with a token, never an id.
 */

import assert from "node:assert/strict";
import test from "node:test";

import { fetchProfile, useTokenSource } from "../api/mentorApi.ts";
import type { LearnerProfileView } from "../api/types";
import { backToLessonOptions, showsHome } from "../lib/navigation.ts";
import { attemptsLabel, masteryPercent, studiedConcepts } from "../lib/profile.ts";
import { harness } from "./buildHarness.mjs";

type Load =
  | { state: "loading" }
  | { state: "failed"; message: string }
  | { state: "ready"; profile: LearnerProfileView };

type Harness = {
  renderProfile: (load: Load, account: string | null) => string;
  renderModeBar: (mode: "text" | "visual") => string;
  renderShellWithProfile: (withProfile: boolean) => string;
};

const view = (await harness()) as Harness;

function profile(concepts: LearnerProfileView["concepts"]): LearnerProfileView {
  return {
    email: "learner@example.test",
    current_level: "intermediate",
    total_attempts: concepts.reduce((n, c) => n + c.attempts, 0),
    concepts,
  };
}

const BINARY = {
  concept_id: "binary_search", concept: "Binary Search",
  mastery_score: 0.75, attempts: 3, active_misconceptions: 1,
};
const STACKS = {
  concept_id: "stacks", concept: "Stacks",
  mastery_score: 0.4, attempts: 1, active_misconceptions: 0,
};

// ------------------------------------------------------------ the numbers

test("mastery is shown as mastery_score × 100, rounded", () => {
  assert.equal(masteryPercent(0.75), 75);
  assert.equal(masteryPercent(0.8), 80);
  assert.equal(masteryPercent(0.6666), 67);
  assert.equal(masteryPercent(0), 0);
  assert.equal(masteryPercent(1), 100);
});

test("a malformed score can never draw outside the bar", () => {
  assert.equal(masteryPercent(1.4), 100);
  assert.equal(masteryPercent(-0.2), 0);
  assert.equal(masteryPercent(Number.NaN), 0);
});

test("a concept with no assessments is never listed", () => {
  const never = { ...STACKS, concept_id: "never", concept: "Never", attempts: 0 };
  assert.deepEqual(studiedConcepts([BINARY, never]).map((c) => c.concept), ["Binary Search"]);
  assert.equal(attemptsLabel(1), "1 assessment");
  assert.equal(attemptsLabel(3), "3 assessments");
});

// ------------------------------------------------------------ the page

test("each studied concept gets its percentage and a progress bar", () => {
  const markup = view.renderProfile({ state: "ready", profile: profile([BINARY, STACKS]) },
    "learner@example.test");

  assert.match(markup, /Binary Search/);
  assert.match(markup, />75%</);
  assert.match(markup, />40%</);
  assert.match(markup, /role="progressbar"[^>]*aria-valuenow="75"/);
  assert.match(markup, /width:75%/);
  assert.match(markup, /3 assessments/);
  assert.match(markup, /1 misconception to work on/);
});

test("the page says what the number means, and not what it doesn't", () => {
  const markup = view.renderProfile({ state: "ready", profile: profile([BINARY]) }, null);
  // Wording updated this phase to the brief's: an estimate from what was
  // demonstrated in assessments, explicitly not course completion.
  assert.match(markup, /estimate based on what you have demonstrated in your\s+assessments/);
  assert.match(markup, /not a measure of how much of a course you have completed/);
  assert.ok(!/course complet|% complete/i.test(markup));
});

test("a new learner sees an invitation, not a row of zeros", () => {
  const markup = view.renderProfile({ state: "ready", profile: profile([]) }, "new@example.test");
  assert.match(markup, /No learning progress yet\./);
  assert.match(markup, /Start a lesson/);
  assert.ok(!/0%/.test(markup), "a 0% was shown for a learner with no history");
  assert.ok(!/progressbar/.test(markup));
});

test("the account is named by email and nothing internal is shown", () => {
  const markup = view.renderProfile({ state: "ready", profile: profile([BINARY]) },
    "learner@example.test");
  assert.match(markup, /learner@example.test/);
  assert.ok(!/[0-9a-f]{8}-[0-9a-f]{4}-/.test(markup), "a user id reached the page");
  assert.ok(!/token|jwt|bearer/i.test(markup));
});

test("loading and failure are both said plainly, with a way to retry", () => {
  assert.match(view.renderProfile({ state: "loading" }, null), /Loading your progress/);
  const failed = view.renderProfile({ state: "failed", message: "Couldn't load." }, null);
  assert.match(failed, /role="alert"/);
  assert.match(failed, /Try again/);
});

test("the profile has its own way back", () => {
  const markup = view.renderProfile({ state: "loading" }, null);
  assert.match(markup, /<button[^>]*class="back-btn"/);
});

test("the header offers the profile to a signed-in learner", () => {
  assert.match(view.renderShellWithProfile(true), /<button[^>]*>Profile<\/button>/);
  assert.ok(!/>Profile</.test(view.renderShellWithProfile(false)));
});

test("the profile is fetched with the token and no identity of any kind", async () => {
  const restore = useTokenSource(async () => "a-token");
  const host = globalThis as { fetch?: unknown };
  const previous = host.fetch;
  let seen: { url: string; init?: RequestInit } | null = null;
  host.fetch = async (url: string, init?: RequestInit) => {
    seen = { url, init };
    return {
      ok: true, status: 200,
      headers: new Map() as unknown as Headers,
      json: async () => profile([]),
    } as unknown as Response;
  };
  try {
    await fetchProfile();
    assert.ok(seen);
    const { url, init } = seen as { url: string; init?: RequestInit };
    assert.match(url, /\/profile$/, "an id was put in the URL");
    assert.equal(init?.method, "GET");
    assert.equal(init?.body, undefined, "a body was sent");
    assert.equal((init?.headers as Record<string, string> | undefined)?.Authorization, "Bearer a-token");
  } finally {
    host.fetch = previous;
    useTokenSource(restore);
  }
});

type Headers = { get(name: string): string | null };

// ------------------------------------------------------ lesson → video → back

test("Back from a video returns to the choice and keeps everything else", () => {
  const lesson = { concept: "Binary Search" };
  const answers = { 1: "A" };
  const outcome = { score: 0.5 };
  const video = { job_id: "v1", status: "rendering" };
  const before = { mode: "visual" as const, lesson, answers, outcome, video };

  const after = backToLessonOptions(before);

  assert.equal(after.mode, null);
  // The same objects, not copies: nothing was reset or refetched.
  assert.equal(after.lesson, lesson);
  assert.equal(after.answers, answers);
  assert.equal(after.outcome, outcome);
  assert.equal(after.video, video);
});

test("Back from the text view goes to the same place", () => {
  assert.equal(backToLessonOptions({ mode: "text" as const }).mode, null);
});

test("Back and Home are different controls going different places", () => {
  const bar = view.renderModeBar("visual");
  assert.match(bar, /<button[^>]*class="back-btn"[^>]*aria-label="Back to this lesson&#x27;s text and video options"|aria-label="Back to this lesson's text and video options"/);
  assert.ok(!/home-btn/.test(bar), "Back was rendered as Home");
  // Home still exists separately while a lesson is on screen.
  assert.equal(showsHome("session"), true);
});

test("the video view offers Back and a switch to reading", () => {
  const bar = view.renderModeBar("visual");
  assert.match(bar, /Back/);
  assert.match(bar, /Read it instead/);
  assert.match(view.renderModeBar("text"), /Watch it instead/);
});

test("Home is offered on the profile page", () => {
  assert.equal(showsHome("input", true), true);
  assert.equal(showsHome("input", false), false);
});

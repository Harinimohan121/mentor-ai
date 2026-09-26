/**
 * What actually reaches the page.
 *
 * The pure tests check the decisions; these check the rendering, which
 * is where a correct decision can still come out as an empty section.
 * They read the HTML React produces for a first paint, so they cover
 * what a learner sees before anything moves, and nothing about timers
 * or playback is claimed here.
 */

import assert from "node:assert/strict";
import test from "node:test";

import { harness } from "./buildHarness.mjs";
import {
  makeAssessment,
  makeConcept,
  makeOutcome,
  makeTrace,
  makeVideo,
} from "./fixtures.ts";

type Harness = {
  renderNextLesson: (outcome: ReturnType<typeof makeOutcome>) => string;
  renderAdaptation: (outcome: ReturnType<typeof makeOutcome>) => string;
  renderJourney: (
    concept: ReturnType<typeof makeConcept>,
    outcome: ReturnType<typeof makeOutcome>,
  ) => string;
  renderReview: (outcome: ReturnType<typeof makeOutcome>) => string;
  renderAssessment: (
    assessment: ReturnType<typeof makeAssessment>,
    answers: Record<number, "A" | "B" | "C" | "D">,
    busy: boolean,
  ) => string;
  renderExplanation: (explanation: {
    title: string;
    overview: string;
    why_it_matters: string;
    key_idea: string;
    how_it_works: string[];
    example: string;
    important_points: string[];
  }) => string;
  renderPlan: (plan: {
    steps: string[];
    explanation_style: string;
    estimated_steps: number;
  }) => string;
  renderVideo: (
    video: ReturnType<typeof makeVideo> | null,
    stalled?: "timeout" | "unreachable" | "unknown" | null,
  ) => string;
};

const view = (await harness()) as Harness;

const EXPLANATION = {
  title: "Hash Tables",
  overview: "A table that finds a value without looking through everything.",
  why_it_matters: "Lookups stop depending on how much you have stored.",
  key_idea: "The key itself tells you where to look.",
  how_it_works: ["Hash the key.", "Go to that bucket.", "Handle a clash."],
  example: "Storing 'ana' in a table of eight buckets.",
  important_points: ["Order is not preserved.", "A bad hash undoes it all."],
};

const PLAN = {
  steps: ["Start from an array lookup", "Introduce hashing", "Handle collisions"],
  explanation_style: "example-driven and visual",
  estimated_steps: 3,
};

// -------------------------------------------------------------- Phase H

test("a generated next lesson renders the lesson itself", () => {
  const markup = view.renderNextLesson(makeOutcome());

  assert.match(markup, /Mentor&#x27;s next explanation|Mentor's next explanation/);
  assert.ok(!markup.includes("isn&#x27;t ready"), "not an error state");
});

test("increase_difficulty is labelled as the harder explanation", () => {
  const markup = view.renderNextLesson(
    makeOutcome({
      decision: {
        action: "increase_difficulty",
        reason: "Every answer held up.",
        target_misconception: null,
        new_explanation_style: null,
        difficulty: "advanced",
      },
    }),
  );

  assert.match(markup, /harder explanation/);
});

test("not_required says the learner is ready to move on", () => {
  const markup = view.renderNextLesson(
    makeOutcome({
      next_visual_explanation: null,
      next_video: null,
      next_lesson: { status: "not_required", reason: null },
    }),
  );

  assert.match(markup, /ready to move on/);
  assert.ok(!/isn&#x27;t ready/.test(markup), "must not read as a failure");
});

test("unavailable renders the backend's reason and a way forward", () => {
  const reason = "Your answers were marked and saved, but Mentor could not " +
    "prepare the next explanation just now.";
  const markup = view.renderNextLesson(
    makeOutcome({
      next_visual_explanation: null,
      next_video: null,
      next_lesson: { status: "unavailable", reason },
    }),
  );

  assert.ok(markup.includes("marked and saved"), "the reason is shown");
  assert.match(markup, /Try this concept again/);
  assert.ok(!/ready to move on/.test(markup), "this is not the same as done");
});

test("the three states produce three different pages", () => {
  const shared = { next_visual_explanation: null, next_video: null };
  const generated = view.renderNextLesson(makeOutcome());
  const notRequired = view.renderNextLesson(
    makeOutcome({ ...shared, next_lesson: { status: "not_required", reason: null } }),
  );
  const unavailable = view.renderNextLesson(
    makeOutcome({ ...shared, next_lesson: { status: "unavailable", reason: null } }),
  );

  assert.equal(new Set([generated, notRequired, unavailable]).size, 3);
  // None of them is blank, which is what a missing case would look like.
  for (const markup of [generated, notRequired, unavailable]) {
    assert.ok(markup.length > 200, "a state rendered as almost nothing");
  }
});

// -------------------------------------------------------------- Phase G

test("the adaptation section explains itself from the trace", () => {
  const markup = view.renderAdaptation(makeOutcome());

  assert.match(markup, /different angle/);
  assert.ok(markup.includes("example-driven and visual"));
  assert.ok(markup.includes("analogy-based"));
});

test("the adaptation section never shows internal reasoning", () => {
  const outcome = makeOutcome();
  const markup = view.renderAdaptation(outcome);

  assert.ok(
    !markup.includes(makeTrace().targeted_misconception ?? ""),
    "the internal misconception reached the learner",
  );
  assert.ok(
    !markup.includes(outcome.decision.reason),
    "the agent's private justification reached the learner",
  );
});

// -------------------------------------------------------------- Phase L

test("the journey is rendered from the response, concept included", () => {
  const markup = view.renderJourney(
    makeConcept({ concept: "Topological Sort" }),
    makeOutcome({}, { correct: 2, total: 5 }),
  );

  assert.ok(markup.includes("Topological Sort"));
  assert.ok(markup.includes("2 / 5"));
  assert.ok(markup.includes("struggling"));
  assert.ok(markup.includes("Re-explain"));
});

// ----------------------------------------------------------- Phases E, F

test("every question renders with its options, and none with a key", () => {
  const assessment = makeAssessment(5);
  const markup = view.renderAssessment(assessment, {}, false);

  for (const question of assessment.questions) {
    assert.ok(markup.includes(question.question), `question ${question.number}`);
  }
  assert.ok(markup.includes("0 of 5 answered"));
  for (const banned of ["correct_option_id", "answer_explanation", "misconception"]) {
    assert.ok(!markup.includes(banned), `${banned} appeared before submission`);
  }
});

test("submitting is blocked until every question is answered", () => {
  const assessment = makeAssessment(3);
  const partial = view.renderAssessment(assessment, { 1: "A" }, false);
  assert.match(partial, /<button[^>]*disabled[^>]*>Submit assessment/);

  const complete = view.renderAssessment(
    assessment,
    { 1: "A", 2: "B", 3: "C" },
    false,
  );
  assert.ok(!/<button[^>]*disabled[^>]*>Submit assessment/.test(complete));
});

test("a submission in flight disables the button and the options", () => {
  // The guard against a double submission that the learner can see.
  const markup = view.renderAssessment(
    makeAssessment(2),
    { 1: "A", 2: "B" },
    true,
  );

  assert.match(markup, /Marking…/);
  assert.match(markup, /<button[^>]*disabled/);
  assert.match(markup, /<input[^>]*disabled/);
});

test("the review shows the marking the backend did, not a recount", () => {
  const markup = view.renderReview(makeOutcome({}, { correct: 3, total: 5 }));

  assert.ok(markup.includes("3"));
  assert.ok(markup.includes("/ 5"));
  assert.ok(markup.includes("60%"));
  // The key is legitimately visible now that the learner has committed.
  assert.match(markup, /Correct answer/);
});

// -------------------------------------------------------- Phases C, D, I

test("the written explanation keeps its sections", () => {
  const markup = view.renderExplanation(EXPLANATION);

  for (const heading of ["The key idea", "Why it matters", "How it works",
                         "A worked example", "Worth knowing"]) {
    assert.ok(markup.includes(heading), heading);
  }
  for (const point of EXPLANATION.how_it_works) {
    assert.ok(markup.includes(point));
  }
});

test("the plan renders its steps and the style it was taught in", () => {
  const markup = view.renderPlan(PLAN);

  for (const step of PLAN.steps) assert.ok(markup.includes(step));
  assert.ok(markup.includes("example-driven and visual"));
});

test("a queued job renders as preparing, not as a broken player", () => {
  const markup = view.renderVideo(makeVideo({ status: "queued" }));

  assert.match(markup, /Preparing your personalized video/);
  assert.ok(!markup.includes("<video"), "nothing to play yet");
});

test("a rendering job says what is happening", () => {
  const markup = view.renderVideo(makeVideo({ status: "rendering" }));
  assert.match(markup, /Drawing the scenes/);
});

test("a ready job renders a real player pointed at the backend", () => {
  const markup = view.renderVideo(
    makeVideo({
      status: "ready",
      video_url: "/videos/lesson-abc.mp4",
      duration_seconds: 44,
      has_audio: true,
    }),
  );

  assert.match(markup, /<video/);
  assert.ok(markup.includes("/videos/lesson-abc.mp4"));
  assert.match(markup, /controls/);
  assert.match(markup, /Narrated lesson/);
});

test("a silent video says so rather than pretending", () => {
  const markup = view.renderVideo(
    makeVideo({ status: "ready", video_url: "/videos/x.mp4", has_audio: false }),
  );
  assert.match(markup, /Silent lesson/);
});

test("a failed render offers the interactive lesson, not a dead retry", () => {
  const markup = view.renderVideo(
    makeVideo({ status: "failed", error: "The video could not be prepared." }),
  );

  assert.match(markup, /no video/);
  assert.match(markup, /interactive version/);
  // No endpoint re-runs a render, so no button may claim to.
  assert.ok(!/Keep waiting/.test(markup));
});

test("a stalled wait offers to keep waiting, because the job may be alive", () => {
  const markup = view.renderVideo(makeVideo({ status: "rendering" }), "timeout");

  assert.match(markup, /Still waiting/);
  assert.match(markup, /Keep waiting/);
});

test("a job the server has forgotten does not offer to keep waiting", () => {
  const markup = view.renderVideo(makeVideo({ status: "rendering" }), "unknown");

  assert.match(markup, /Still waiting/);
  assert.ok(!/Keep waiting/.test(markup), "waiting cannot help here");
  assert.match(markup, /interactive version/);
});

// -------------------------------------------------------------- Phase O

test("the assessment is a keyboard-usable radio group, properly grouped", () => {
  const markup = view.renderAssessment(makeAssessment(2), {}, false);

  assert.match(markup, /type="radio"/);
  assert.match(markup, /name="q-1"/);
  assert.match(markup, /name="q-2"/);
  assert.match(markup, /<fieldset/);
  assert.match(markup, /<legend/);
});

test("waiting and failing states announce themselves to a screen reader", () => {
  assert.match(view.renderVideo(makeVideo({ status: "queued" })), /role="status"/);
  assert.match(
    view.renderVideo(makeVideo({ status: "failed" })),
    /role="status"/,
  );
});

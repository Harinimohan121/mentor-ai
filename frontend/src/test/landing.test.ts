/**
 * The landing page: the first screen, and the one place Mentor explains
 * itself.
 *
 * Two kinds of check. The rendered page is read for what a visitor must
 * be able to do — get to an account, or straight to learning — and for
 * what it must not do, like ask for anything before sign-in. And the
 * demo lesson is checked as a lesson: it teaches binary search, so the
 * search it shows has to be a correct one.
 */

import assert from "node:assert/strict";
import test from "node:test";

import {
  DEMO_STEPS,
  DEMO_TARGET,
  DEMO_VALUES,
  cellState,
} from "../lib/landingDemo.ts";
import { harness } from "./buildHarness.mjs";

type Harness = {
  renderLanding: (signedIn: boolean) => string;
  renderAuthScreenAs: (mode: "sign-in" | "sign-up") => string;
  renderShellWithBrand: (withBrand: boolean, wide: boolean) => string;
};

const view = (await harness()) as Harness;

// ------------------------------------------------------------- the page

test("the landing page says what Mentor is", () => {
  const markup = view.renderLanding(false);
  assert.match(markup, /<h1[^>]*>/);
  assert.match(markup, /Adaptive visual learning/);
  assert.match(markup, /How Mentor teaches/);
});

test("it walks through every stage a request passes through, in order", () => {
  const markup = view.renderLanding(false);
  const stages = [
    "You ask",
    "Concept analysis",
    "Explanation &amp; plan",
    "Visual lesson",
    "Assessment",
    "Adaptation",
  ];
  let from = 0;
  for (const stage of stages) {
    const at = markup.indexOf(stage, from);
    assert.ok(at >= 0, `missing or out of order: ${stage}`);
    from = at;
  }
  assert.match(markup, /<ol class="pipeline"/, "the stages are not an ordered list");
});

test("the arrows between stages are decoration, not content", () => {
  const markup = view.renderLanding(false);
  const arrows = markup.match(/class="pipeline-arrow"[^>]*/g) ?? [];
  assert.equal(arrows.length, 5, "one arrow between each pair of stages");
  for (const arrow of arrows) assert.match(arrow, /aria-hidden="true"/);
});

test("a signed-out visitor can create an account or sign in", () => {
  const markup = view.renderLanding(false);
  assert.match(markup, /Create an account/);
  assert.match(markup, />Sign in</);
  assert.ok(!/Start learning/.test(markup));
});

test("a signed-in learner is offered learning, not an account", () => {
  const markup = view.renderLanding(true);
  assert.match(markup, /Start learning/);
  assert.ok(!/Create an account/.test(markup));
  assert.ok(!/>Sign in</.test(markup));
});

test("the landing page asks for nothing", () => {
  // Before sign-in there is nothing to type, and certainly no identity.
  for (const markup of [view.renderLanding(false), view.renderLanding(true)]) {
    assert.ok(!/<input|<textarea|<form/.test(markup), "a field on the landing page");
    assert.ok(!/learner[-_ ]?id/i.test(markup));
  }
});

test("every control on the landing page is a real button", () => {
  const markup = view.renderLanding(false);
  const buttons = markup.match(/<button[^>]*>/g) ?? [];
  assert.ok(buttons.length > 0);
  for (const button of buttons) assert.match(button, /type="button"/);
});

// ------------------------------------------------------------- the demo

test("the demo lesson is labelled and its caption is announced", () => {
  const markup = view.renderLanding(false);
  assert.match(markup, /<figure[^>]*aria-label="A sample Mentor lesson: binary search"/);
  assert.match(markup, /class="demo-caption" aria-live="polite"/);
  assert.match(markup, new RegExp(DEMO_STEPS[0].caption));
});

test("the demo can be stepped by hand, for anyone who turned motion off", () => {
  const markup = view.renderLanding(false);
  const dots = markup.match(/aria-label="Show step \d+ of \d+"/g) ?? [];
  assert.equal(dots.length, DEMO_STEPS.length);
  assert.match(markup, /aria-current="step"/);
});

test("the demo teaches a correct binary search", () => {
  const values = [...DEMO_VALUES];
  assert.deepEqual(values, [...values].sort((a, b) => a - b), "the list is not sorted");

  const looks = DEMO_STEPS.filter((step) => step.mid !== undefined);
  for (const step of looks) {
    assert.ok(step.low !== undefined && step.high !== undefined);
    assert.equal(
      step.mid,
      Math.floor((step.low! + step.high!) / 2),
      `mid is not the middle at "${step.caption}"`,
    );
    // The caption names the value actually looked at.
    assert.ok(step.caption.includes(String(values[step.mid!])), step.caption);
  }

  const last = DEMO_STEPS[DEMO_STEPS.length - 1];
  assert.equal(last.found, true);
  assert.equal(values[last.mid!], DEMO_TARGET);
  assert.ok(last.caption.includes(`three looks`));
  assert.equal(looks.length, 3);
});

test("nothing ruled out is ever the answer", () => {
  const answer = DEMO_VALUES.indexOf(DEMO_TARGET as (typeof DEMO_VALUES)[number]);
  for (const step of DEMO_STEPS) {
    assert.ok(!step.ruledOut.includes(answer), `the target was discarded: ${step.caption}`);
    if (step.low !== undefined) {
      assert.ok(step.low <= answer && answer <= step.high!, `lost the target: ${step.caption}`);
    }
  }
});

test("the demo draws cells in the same states the videos use", () => {
  const [, , looking, halved] = DEMO_STEPS;
  assert.equal(cellState(looking, 4), "highlighted");
  assert.equal(cellState(halved, 0), "muted");
  assert.equal(cellState(halved, 7), "default");
  assert.equal(cellState(DEMO_STEPS[DEMO_STEPS.length - 1], 5), "active");
});

// ------------------------------------------------------- getting around

test("each account form can be opened directly", () => {
  assert.match(view.renderAuthScreenAs("sign-up"), /Create your account/);
  assert.match(view.renderAuthScreenAs("sign-in"), /Sign in to Mentor/);
});

test("the wordmark leads back to the landing page when offered", () => {
  assert.match(view.renderShellWithBrand(true, false), /<button[^>]*class="brand-btn"/);
  assert.ok(!/brand-btn/.test(view.renderShellWithBrand(false, false)));
});

test("the landing page gets the wide layout", () => {
  assert.match(view.renderShellWithBrand(false, true), /class="main main-wide"/);
  assert.match(view.renderShellWithBrand(false, false), /class="main"/);
});

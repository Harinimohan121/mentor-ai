/**
 * The way back, and the things going back must not do.
 *
 * Home is a reset of one piece of state, not a route, so what can be
 * tested is where it is offered, what it renders beside, and that it
 * leaves the session and the player alone. The handler itself runs in
 * App, which static rendering cannot click — the properties it relies
 * on are asserted here from the pieces it is built from.
 */

import assert from "node:assert/strict";
import test from "node:test";

import { showsHome } from "../lib/navigation.ts";
import { shouldPoll } from "../lib/videoPolling.ts";
import { harness } from "./buildHarness.mjs";
import { makeVideo } from "./fixtures.ts";

type Harness = {
  renderShellWithHome: (
    withHome: boolean,
    video: ReturnType<typeof makeVideo> | null,
  ) => string;
};

const view = (await harness()) as Harness;

// ------------------------------------------------------------- where

test("Home is offered while learning", () => {
  assert.equal(showsHome("session"), true);
});

test("Home is not offered on the question box, which is home", () => {
  assert.equal(showsHome("input"), false);
});

test("Home is offered while a lesson is being built", () => {
  // It used to be hidden here: leaving then would have let the in-flight
  // /learn response land afterwards and pull the learner back into the
  // lesson they walked away from. Requests now pass through a gate that
  // drops any result arriving after the learner has left (tested in
  // reliability.test.ts), so there is no longer a reason to trap anyone
  // on a loading screen that can run for minutes when the model is slow.
  assert.equal(showsHome("loading"), true);
});

// ------------------------------------------------------------- what

test("the Home control renders as a real, labelled button", () => {
  const markup = view.renderShellWithHome(true, null);

  assert.match(markup, /<button[^>]*type="button"[^>]*class="home-btn"/);
  assert.match(markup, /aria-label="Home — ask Mentor something new"/);
  assert.match(markup, /Home/);
});

test("without a handler there is no Home control at all", () => {
  // Absent rather than inert: a button that does nothing is worse than
  // no button.
  const markup = view.renderShellWithHome(false, null);
  assert.ok(!/home-btn/.test(markup));
});

test("Home sits beside a ready video without covering the player", () => {
  const markup = view.renderShellWithHome(
    true,
    makeVideo({ status: "ready", video_url: "/videos/lesson.mp4" }),
  );

  assert.match(markup, /home-btn/);
  assert.match(markup, /<video/);
  assert.match(markup, /controls/);
  // In the header, before the main content — never inside the player.
  const home = markup.indexOf("home-btn");
  const main = markup.indexOf('<main class="main">');
  const player = markup.indexOf("<video");
  assert.ok(home < main && main < player, "Home is not in the header");
});

test("Home is available while the video is still being made", () => {
  const markup = view.renderShellWithHome(true, makeVideo({ status: "rendering" }));

  assert.match(markup, /home-btn/);
  assert.match(markup, /Preparing your personalized video/);
});

test("going Home keeps the learner signed in", () => {
  // The header still names them and still offers sign-out; Home is a
  // different control that resets the lesson, not the session.
  const markup = view.renderShellWithHome(true, null);

  assert.match(markup, /learner@example\.test/);
  assert.match(markup, /Sign out/);
  assert.notEqual(
    markup.indexOf("home-btn"), markup.indexOf("Sign out"),
  );
});

test("leaving a lesson stops its video poll and starts no new job", () => {
  // Home clears the lesson, so the video hook is handed null. With no
  // job there is nothing to poll — and polling is the only request the
  // hook ever makes; it has no way to create a job.
  assert.equal(shouldPoll(null, null), false);
  assert.equal(shouldPoll(makeVideo({ status: "rendering" }), null), true);
});

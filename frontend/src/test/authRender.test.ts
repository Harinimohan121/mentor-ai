/**
 * What an unauthenticated visitor sees, and what a signed-in one does.
 *
 * Rendered HTML rather than a description of it, because the properties
 * that matter here are properties of the markup: a password field that
 * is actually a password field, a form that autocomplete can help with,
 * and — the one that matters most — no learner-identity input anywhere
 * on the page.
 */

import assert from "node:assert/strict";
import test from "node:test";

import { harness } from "./buildHarness.mjs";

type Harness = {
  renderAuthScreen: () => string;
  renderAuthUnconfigured: () => string;
  renderConfirmEmail: (email: string) => string;
  renderShell: (account: string | null, withSignOut: boolean) => string;
};

const view = (await harness()) as Harness;

// ------------------------------------------------------------- signed out

test("the signed-out visitor gets a sign-in form", () => {
  const markup = view.renderAuthScreen();

  assert.match(markup, /Sign in to Mentor/);
  assert.match(markup, /type="email"/);
  assert.match(markup, /type="password"/);
  assert.match(markup, /<button[^>]*type="submit"/);
});

test("the password field is a password field", () => {
  // Not a styling detail: it is what stops the credential being shown
  // on screen, stored as a normal form value by the browser, or
  // captured by a screen recording.
  const markup = view.renderAuthScreen();
  const passwordInput = /<input[^>]*id="password"[^>]*>/.exec(markup)?.[0] ?? "";

  assert.match(passwordInput, /type="password"/);
  assert.match(passwordInput, /autoComplete="current-password"|autocomplete="current-password"/);
});

test("nothing on the sign-in screen is pre-filled", () => {
  const markup = view.renderAuthScreen();
  assert.ok(!/value="[^"]+"/.test(markup), markup.match(/value="[^"]+"/)?.[0]);
});

test("the submit button starts disabled, with nothing typed", () => {
  const markup = view.renderAuthScreen();
  assert.match(markup, /<button[^>]*type="submit"[^>]*disabled/);
});

test("there is a way to reach signup from sign-in", () => {
  const markup = view.renderAuthScreen();
  assert.match(markup, /Sign up/);
  assert.match(markup, /Don&#x27;t have an account|Don't have an account/);
});

test("an unconfigured project says which variables are missing", () => {
  // Naming the variables, never a value.
  const markup = view.renderAuthUnconfigured();

  assert.match(markup, /isn&#x27;t configured|isn't configured/);
  assert.match(markup, /VITE_SUPABASE_URL/);
  assert.match(markup, /VITE_SUPABASE_ANON_KEY/);
  assert.ok(!markup.includes("DATABASE_URL"), "the database URL is not the browser's business");
  assert.ok(!/supabase\.co/.test(markup), "no real project is named");
});

test("no screen offers a learner id to type", () => {
  // The identity change, as a property of the page. There used to be a
  // field here that let the caller name whose progress a session
  // touched; there is nowhere to put one now.
  for (const markup of [view.renderAuthScreen(), view.renderAuthUnconfigured()]) {
    assert.ok(!/learner-id|Learner ID|learner_id/i.test(markup), markup.slice(0, 200));
  }
});

// ------------------------------------------------------------ signing up

test("a signup awaiting confirmation is shown as a state, not a failure", () => {
  // Supabase's default: signup succeeds and returns no session. A
  // learner shown nothing here is left looking at a form that appears
  // to have done nothing.
  const markup = view.renderConfirmEmail("learner@example.test");

  assert.match(markup, /Check your email/);
  assert.match(markup, /learner@example\.test/);
  assert.match(markup, /Back to sign in/);
  // Announced, and not dressed up as an error.
  assert.match(markup, /role="status"/);
  assert.ok(!/role="alert"/.test(markup));
  assert.ok(!/error/i.test(markup), "a successful signup read as a failure");
});

test("the confirmation notice repeats the address that was used", () => {
  // So a typo is visible at the point where it can still be corrected.
  const markup = view.renderConfirmEmail("typo@exmaple.test");
  assert.match(markup, /typo@exmaple\.test/);
});

// -------------------------------------------------------------- signed in

test("a signed-in learner is named by email, with a way out", () => {
  const markup = view.renderShell("learner@example.test", true);

  assert.match(markup, /learner@example\.test/);
  assert.match(markup, /Sign out/);
  assert.match(markup, /the learning interface/);
});

test("the header never shows the user id", () => {
  // It is a storage key. A learner has no use for it, and it belongs in
  // the collapsed developer panel.
  const markup = view.renderShell("learner@example.test", true);
  assert.ok(!/[0-9a-f]{8}-[0-9a-f]{4}-/.test(markup));
});

test("signed out, the header names nobody and offers no sign-out", () => {
  const markup = view.renderShell(null, false);

  assert.ok(!/Sign out/.test(markup));
  assert.ok(!/@/.test(markup));
  assert.match(markup, /MENTOR/);
});

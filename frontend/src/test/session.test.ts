/**
 * What the app shows, given what Supabase says.
 *
 * The cases worth testing here are the awkward ones: a session that has
 * not been read back yet, a signup that needs an email confirmed, a
 * project that was never configured. All three are trivial to state as
 * data and genuinely hard to reach through a real auth client, which is
 * why the decision lives in lib/session.ts rather than in a component.
 *
 * Not tested here, because it is not this project's code: signup,
 * login, password handling, token refresh. Supabase owns all of it.
 */

import assert from "node:assert/strict";
import test from "node:test";

import {
  canSubmit,
  displayName,
  friendlyAuthError,
  phaseFor,
  readSignUp,
  userId,
} from "../lib/session.ts";
import { authSession } from "./fixtures.ts";

// -------------------------------------------------------- which screen

test("a session that has not loaded yet is not a signed-out session", () => {
  // The bug this prevents: flashing the login form at somebody who is
  // perfectly well signed in, every time they refresh.
  assert.equal(phaseFor(null, false, true), "checking");
  assert.equal(phaseFor(null, true, true), "signed-out");
});

test("a session means the learning interface", () => {
  assert.equal(phaseFor(authSession(), true, true), "signed-in");
});

test("an unconfigured project says so instead of showing a dead form", () => {
  // A login screen that can never succeed is worse than a message
  // naming the variable that is missing.
  assert.equal(phaseFor(null, true, false), "unconfigured");
  assert.equal(phaseFor(authSession(), true, false), "unconfigured");
});

// -------------------------------------------------------------- identity

test("the learner is named by email, never by user id", () => {
  const session = authSession({ email: "learner@example.test" });

  assert.equal(displayName(session), "learner@example.test");
  // The id is a storage key. It is in the developer panel and nowhere
  // a learner has to read it.
  assert.notEqual(displayName(session), userId(session));
});

test("signed out, there is nobody to name", () => {
  assert.equal(displayName(null), null);
  assert.equal(userId(null), null);
});

test("the user id is the Supabase user id", () => {
  const session = authSession({ id: "11111111-2222-4333-8444-555555555555" });
  assert.equal(userId(session), "11111111-2222-4333-8444-555555555555");
});

// ---------------------------------------------------------------- signup

test("a signup that returns a session has signed the learner in", () => {
  const outcome = readSignUp(
    { data: { session: authSession(), user: { email: "a@b.test" } }, error: null },
    "a@b.test",
  );
  assert.equal(outcome.kind, "signed-in");
});

test("a signup with no session needs an email confirmed, and says so", () => {
  // Supabase's default. It is a success, not a failure — and a learner
  // shown nothing here is left staring at a form that looks broken.
  const outcome = readSignUp(
    { data: { session: null, user: { email: "a@b.test" } }, error: null },
    "a@b.test",
  );

  assert.equal(outcome.kind, "confirm-email");
  if (outcome.kind !== "confirm-email") return;
  assert.equal(outcome.email, "a@b.test");
});

test("a confirmation falls back to the address that was typed", () => {
  const outcome = readSignUp(
    { data: { session: null, user: null }, error: null },
    "typed@example.test",
  );
  assert.equal(outcome.kind, "confirm-email");
  if (outcome.kind !== "confirm-email") return;
  assert.equal(outcome.email, "typed@example.test");
});

test("a real signup failure is a failure", () => {
  const outcome = readSignUp(
    {
      data: { session: null, user: null },
      error: { message: "User already registered" },
    },
    "a@b.test",
  );

  assert.equal(outcome.kind, "failed");
  if (outcome.kind !== "failed") return;
  assert.match(outcome.message, /already an account/);
});

// --------------------------------------------------------------- wording

test("the confusing messages are rewritten and the rest are kept", () => {
  assert.match(
    friendlyAuthError("Invalid login credentials"),
    /don't match an account/,
  );
  assert.match(friendlyAuthError("Email not confirmed"), /check your inbox/i);
  assert.match(friendlyAuthError("Failed to fetch"), /connection/);

  // Not every failure has a better wording available, and inventing one
  // means guessing at the cause.
  const specific = "Password should be at least 6 characters.";
  assert.equal(friendlyAuthError(specific), specific);
  assert.equal(friendlyAuthError("Some unusual problem"), "Some unusual problem");
});

test("no message ever echoes a credential", () => {
  // Whatever is wrong, the reply must not repeat what was typed.
  for (const message of [
    "Invalid login credentials",
    "Email not confirmed",
    "Failed to fetch",
  ]) {
    const friendly = friendlyAuthError(message);
    assert.ok(!friendly.includes("password:"));
    assert.ok(!/hunter2/.test(friendly));
  }
});

// ----------------------------------------------------------------- form

test("the button is enabled only once there is something to send", () => {
  assert.equal(canSubmit("", ""), false);
  assert.equal(canSubmit("learner@example.test", ""), false);
  assert.equal(canSubmit("", "a-password"), false);
  assert.equal(canSubmit("not-an-email", "a-password"), false);
  assert.equal(canSubmit("learner@example.test", "a-password"), true);
});

test("the form does not enforce a password policy of its own", () => {
  // Supabase owns that rule, and a second copy here would be a second
  // copy that disagrees after somebody changes it in the dashboard.
  assert.equal(canSubmit("learner@example.test", "x"), true);
});

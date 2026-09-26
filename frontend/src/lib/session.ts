/**
 * What the app should be showing, given what Supabase says.
 *
 * Pure functions over a session object, separated from the component
 * that renders them for the same reason every other decision in this
 * project is: the interesting cases — a session that has not loaded
 * yet, a signup that needs an email confirmed, a token that expired
 * while the tab was in the background — are awkward to reach through a
 * real auth client and trivial to state here.
 *
 * Nothing in this file handles a password, stores a token or refreshes
 * anything. Supabase's client owns all of that.
 */

import type { Session } from "@supabase/supabase-js";

export type AuthPhase =
  /** The session has not been read back from storage yet. */
  | "checking"
  /** No session: show the login screen. */
  | "signed-out"
  /** A session: show the learning interface. */
  | "signed-in"
  /** Configured with no Supabase project at all. */
  | "unconfigured";

export function phaseFor(
  session: Session | null,
  checked: boolean,
  configured: boolean,
): AuthPhase {
  if (!configured) return "unconfigured";
  if (!checked) return "checking";
  return session ? "signed-in" : "signed-out";
}

/**
 * How to name the person who is signed in.
 *
 * Their email, because that is what they typed and what they will
 * recognise. Never the user id: it is a UUID, it means nothing to them,
 * and putting it in the header would be showing an internal key to
 * somebody who has no use for it. It is in the developer panel instead.
 */
export function displayName(session: Session | null): string | null {
  return session?.user?.email ?? null;
}

export function userId(session: Session | null): string | null {
  return session?.user?.id ?? null;
}

/**
 * Whether a signup produced an account that can be used immediately.
 *
 * With email confirmation on — Supabase's default — signUp succeeds and
 * returns a user with no session. That is not a failure and must not be
 * shown as one, but it is also not a login: the learner has to confirm
 * before they can sign in, and telling them nothing leaves them staring
 * at a form that appears to have done nothing.
 */
export type SignUpOutcome =
  | { kind: "signed-in" }
  | { kind: "confirm-email"; email: string }
  | { kind: "failed"; message: string };

export interface SignUpResult {
  data: { session: Session | null; user: { email?: string | null } | null };
  error: { message: string } | null;
}

export function readSignUp(result: SignUpResult, email: string): SignUpOutcome {
  if (result.error) {
    return { kind: "failed", message: friendlyAuthError(result.error.message) };
  }
  if (result.data.session) return { kind: "signed-in" };
  return { kind: "confirm-email", email: result.data.user?.email ?? email };
}

/**
 * Supabase's own wording, kept unless it is unhelpful.
 *
 * Only the handful of messages that are confusing out of context get
 * rewritten. Inventing a friendlier message for every failure would
 * mean guessing at causes, and a learner told "something went wrong"
 * when the real answer is "confirm your email" is worse off than one
 * told the truth.
 */
export function friendlyAuthError(message: string): string {
  const lower = message.toLowerCase();

  if (lower.includes("invalid login credentials")) {
    return "That email and password don't match an account.";
  }
  if (lower.includes("email not confirmed")) {
    return "Confirm your email address first — check your inbox for the link.";
  }
  if (lower.includes("user already registered")) {
    return "There's already an account with that email. Try signing in.";
  }
  if (lower.includes("password should be")) {
    return message;
  }
  if (lower.includes("failed to fetch") || lower.includes("network")) {
    return "Couldn't reach the sign-in service. Check your connection and try again.";
  }
  return message;
}

/** Enough to attempt a sign-in. Deliberately not a password policy. */
export function canSubmit(email: string, password: string): boolean {
  return email.trim().length > 3 && email.includes("@") && password.length > 0;
}

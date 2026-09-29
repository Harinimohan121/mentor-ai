import { useState } from "react";
import { signIn, signUp } from "../lib/supabase";
import { canSubmit, friendlyAuthError, readSignUp } from "../lib/session";
import type { SignUpOutcome } from "../lib/session";

/**
 * Sign in, or make an account. One screen, two modes.
 *
 * Nothing here touches a password beyond handing it to Supabase's
 * client. It is never stored, never logged, never sent to Mentor's own
 * API and never kept in state longer than the form is on screen.
 *
 * The confirmation state is a real state, not an error. With email
 * confirmation enabled — Supabase's default — signing up succeeds and
 * returns no session, and a learner who is shown nothing at that point
 * is left staring at a form that looks broken.
 */

type Mode = "sign-in" | "sign-up";

export type AuthMode = Mode;

/**
 * `initialMode` is which form the visitor asked for on the landing page:
 * "Create an account" opens signup, "Sign in" opens sign-in.
 */
export function AuthScreen({ initialMode = "sign-in" }: { initialMode?: Mode } = {}) {
  const [mode, setMode] = useState<Mode>(initialMode);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<SignUpOutcome | null>(null);

  const ready = canSubmit(email, password) && !busy;

  function switchTo(next: Mode) {
    setMode(next);
    setError(null);
    setConfirm(null);
    setPassword("");
  }

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (!ready) return;

    setBusy(true);
    setError(null);
    setConfirm(null);

    try {
      if (mode === "sign-up") {
        const outcome = readSignUp(
          // Shapes line up; the cast keeps lib/session free of an
          // import from the auth client so it stays testable on its own.
          (await signUp(email.trim(), password)) as never,
          email.trim(),
        );
        if (outcome.kind === "failed") setError(outcome.message);
        else if (outcome.kind === "confirm-email") setConfirm(outcome);
        // 'signed-in' needs nothing: the session listener swaps the screen.
      } else {
        const { error: failed } = await signIn(email.trim(), password);
        if (failed) setError(friendlyAuthError(failed.message));
      }
    } catch (caught) {
      setError(
        friendlyAuthError(
          caught instanceof Error ? caught.message : "Something went wrong.",
        ),
      );
    } finally {
      setBusy(false);
      // The password has done its job. Holding it in state after the
      // request is over serves nothing.
      if (mode === "sign-up") setPassword("");
    }
  }

  if (confirm?.kind === "confirm-email") {
    return (
      <ConfirmEmailNotice
        email={confirm.email}
        onBack={() => switchTo("sign-in")}
      />
    );
  }

  return (
    <form className="auth appear" onSubmit={handleSubmit}>
      <div className="auth-head">
        <h1>{mode === "sign-in" ? "Sign in to Mentor" : "Create your account"}</h1>
        <p>
          {mode === "sign-in"
            ? "Your progress, misconceptions and learning history are kept against your account."
            : "One account keeps your learning history across sessions and devices."}
        </p>
      </div>

      {error && (
        <div className="error" role="alert">
          <span className="error-body">{error}</span>
        </div>
      )}

      <div className="field">
        <label htmlFor="email">Email</label>
        <input
          id="email"
          className="input input-wide"
          type="email"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          autoComplete="email"
          disabled={busy}
          required
        />
      </div>

      <div className="field">
        <label htmlFor="password">Password</label>
        <input
          id="password"
          className="input input-wide"
          type="password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          autoComplete={
            mode === "sign-in" ? "current-password" : "new-password"
          }
          disabled={busy}
          required
        />
      </div>

      <button type="submit" className="btn btn-primary" disabled={!ready}>
        {busy
          ? mode === "sign-in"
            ? "Signing in…"
            : "Creating your account…"
          : mode === "sign-in"
            ? "Sign in"
            : "Create account"}
      </button>

      <p className="auth-switch">
        {mode === "sign-in" ? (
          <>
            Don't have an account?{" "}
            <button
              type="button"
              className="text-btn"
              onClick={() => switchTo("sign-up")}
            >
              Sign up
            </button>
          </>
        ) : (
          <>
            Already have an account?{" "}
            <button
              type="button"
              className="text-btn"
              onClick={() => switchTo("sign-in")}
            >
              Sign in
            </button>
          </>
        )}
      </p>
    </form>
  );
}

/**
 * What a learner sees when signup worked but the account is not usable yet.
 *
 * Its own component so it can be rendered — and therefore tested — on
 * its own. It is a real state, not an error: with Supabase's default
 * settings signup succeeds and returns no session, and somebody shown
 * nothing at that point is left looking at a form that appears to have
 * done nothing at all.
 */
export function ConfirmEmailNotice({
  email,
  onBack,
}: {
  email: string;
  onBack: () => void;
}) {
  return (
    <div className="auth appear" role="status">
      <div className="auth-head">
        <h1>Check your email</h1>
        <p>
          We've sent a confirmation link to <strong>{email}</strong>. Open it,
          then come back and sign in.
        </p>
      </div>
      <button type="button" className="btn btn-primary" onClick={onBack}>
        Back to sign in
      </button>
    </div>
  );
}

/**
 * What to show when nobody has configured a Supabase project.
 *
 * A blank login form that can never succeed is worse than a message
 * saying what is missing — and the message names variables, never
 * values.
 */
export function AuthUnconfigured() {
  return (
    <div className="auth appear">
      <div className="auth-head">
        <h1>Mentor isn't configured yet</h1>
        <p>
          Sign-in needs a Supabase project. Copy{" "}
          <code>frontend/.env.example</code> to <code>frontend/.env.local</code>{" "}
          and fill in <code>VITE_SUPABASE_URL</code> and{" "}
          <code>VITE_SUPABASE_ANON_KEY</code>, then restart the dev server.
        </p>
      </div>
      <p className="hint">
        Use the same project as <code>backend/.env</code>: the backend
        verifies tokens against that project's public keys.
      </p>
    </div>
  );
}

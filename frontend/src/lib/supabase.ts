import { createClient } from "@supabase/supabase-js";
import type { Session, SupabaseClient, User } from "@supabase/supabase-js";

/**
 * The one place the browser talks to Supabase Auth.
 *
 * Mentor does not handle passwords. Signup, login, session storage and
 * token refresh all belong to Supabase's own client, which is why this
 * file is thin: writing any of that ourselves would mean writing the
 * part of an application that is easiest to get quietly wrong.
 *
 * Two values configure it, and both are meant to be public. The project
 * URL is in every request the browser makes anyway, and the publishable
 * anon key is designed to ship to a browser — neither grants anything on
 * its own, because Supabase authorizes on the token, not on these.
 *
 * What must never appear here, or anywhere else under src/: the database
 * URL, the database password, or a service-role key. Vite inlines every
 * VITE_ variable into the bundle it serves, so a secret in this file is
 * a secret published to everyone who loads the page.
 */

const SUPABASE_URL = import.meta.env?.VITE_SUPABASE_URL ?? "";

// Supabase has renamed this value: older projects call it the anon key
// and current ones call it the publishable key. They are the same thing
// and either spelling works, so a checkout does not break because the
// dashboard changed its wording.
const SUPABASE_ANON_KEY =
  import.meta.env?.VITE_SUPABASE_ANON_KEY ??
  import.meta.env?.VITE_SUPABASE_PUBLISHABLE_KEY ??
  "";

/** Whether the app has been given enough to authenticate anyone at all. */
export function isConfigured(): boolean {
  return Boolean(SUPABASE_URL && SUPABASE_ANON_KEY);
}

let client: SupabaseClient | null = null;

/**
 * The shared client, built on first use.
 *
 * Built lazily so that a misconfigured checkout shows a readable message
 * instead of a blank page: `createClient` throws when it is handed an
 * empty URL, and doing that at import time would take the whole bundle
 * down before anything could explain why.
 *
 * `persistSession` and `autoRefreshToken` are the defaults and are named
 * anyway, because they are what make a page refresh keep the learner
 * signed in and what keeps the access token fresh without this project
 * implementing refresh logic of its own.
 */
export function supabase(): SupabaseClient {
  if (!isConfigured()) {
    throw new Error(
      "Supabase is not configured: set VITE_SUPABASE_URL and " +
        "VITE_SUPABASE_ANON_KEY (or VITE_SUPABASE_PUBLISHABLE_KEY) in " +
        "frontend/.env.local",
    );
  }
  client ??= createClient(SUPABASE_URL, SUPABASE_ANON_KEY, {
    auth: {
      persistSession: true,
      autoRefreshToken: true,
      detectSessionInUrl: true,
    },
  });
  return client;
}

export type { Session, User };

/** The access token to send to Mentor's API, or null if signed out. */
export async function accessToken(): Promise<string | null> {
  if (!isConfigured()) return null;
  // getSession() refreshes an expired token before returning it, which
  // is why the token is fetched per request rather than cached here.
  const { data } = await supabase().auth.getSession();
  return data.session?.access_token ?? null;
}

export async function currentSession(): Promise<Session | null> {
  if (!isConfigured()) return null;
  const { data } = await supabase().auth.getSession();
  return data.session;
}

export async function signIn(email: string, password: string) {
  return supabase().auth.signInWithPassword({ email, password });
}

export async function signUp(email: string, password: string) {
  return supabase().auth.signUp({ email, password });
}

export async function signOut() {
  return supabase().auth.signOut();
}

/** Call `listener` whenever the session starts, ends or is refreshed. */
export function onAuthChange(listener: (session: Session | null) => void) {
  if (!isConfigured()) return () => {};
  const { data } = supabase().auth.onAuthStateChange((_event, session) => {
    listener(session);
  });
  return () => data.subscription.unsubscribe();
}

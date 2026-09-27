/**
 * Where the Home control is offered, and what waiting looks like.
 *
 * The app is one page with three phases rather than a set of routes,
 * and it stays that way: a router would be a second source of truth for
 * something a single piece of state already describes. "Home" is the
 * input phase — the question box — with the signed-in session kept.
 */

export type Phase = "input" | "loading" | "session";

/**
 * Whether the Home control should be shown.
 *
 * While learning, and while a lesson is being prepared. It used to be
 * hidden during loading, because leaving then would have let the
 * in-flight response land afterwards and pull the learner back into the
 * lesson they walked away from. Requests now go through a gate that
 * drops any result arriving after the learner has left, so there is no
 * longer a reason to trap them on a loading screen that can run for a
 * minute or more when the model is slow.
 */
export function showsHome(phase: Phase): boolean {
  return phase === "session" || phase === "loading";
}

/**
 * How long the browser waits for a lesson before giving up.
 *
 * A lesson is five model calls in sequence. On a good day that is under
 * a minute; the provider's own deadline is about sixty seconds a call,
 * so a request that has run three minutes is not going to be rescued by
 * waiting longer. Giving up turns an apparently frozen screen into a
 * clear failure the learner can act on.
 */
export const LEARN_TIMEOUT_MS = 180_000;

/** After this long, the wait is unusual and the screen says so. */
export const SLOW_AFTER_SECONDS = 40;

export function isSlow(elapsedSeconds: number): boolean {
  return elapsedSeconds >= SLOW_AFTER_SECONDS;
}

/** What to say about the wait so far. True at every point, never a guess. */
export function loadingNote(elapsedSeconds: number): string {
  if (!isSlow(elapsedSeconds)) {
    return "This usually takes under a minute.";
  }
  return (
    "This is taking longer than usual — Mentor's AI service is responding " +
    "slowly. You can keep waiting, or go back and try again later."
  );
}

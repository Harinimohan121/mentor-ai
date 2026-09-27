/**
 * Where the Home control is offered, and what going home means.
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
 * Only while learning. On the input screen the learner is already home,
 * and during loading a /learn request is in flight: leaving then would
 * let its response land afterwards and pull the learner back into a
 * lesson they walked away from. Offering Home only once there is
 * something to leave keeps that impossible rather than merely handled.
 */
export function showsHome(phase: Phase): boolean {
  return phase === "session";
}

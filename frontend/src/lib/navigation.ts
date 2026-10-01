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
export function showsHome(phase: Phase, profileOpen = false): boolean {
  return profileOpen || phase === "session" || phase === "loading";
}

/** How a learner is taking in the current lesson, once they have chosen. */
export type LessonMode = "text" | "visual";

/**
 * What Back does from the text or video view: return to the choice.
 *
 * Back and Home are different on purpose. Home abandons the lesson and
 * returns to the question box. Back keeps everything — the lesson, the
 * answers ticked so far, a marked result, the video job — and changes
 * exactly one thing: which view of it is on screen. Written as a
 * function of the whole state so a test can hold it to that: whatever
 * goes in comes out untouched, except the mode.
 */
export function backToLessonOptions<T extends { mode: LessonMode | null }>(
  state: T,
): T {
  return { ...state, mode: null };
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
    "Still working — this is taking longer than usual because Mentor's AI " +
    "service is responding " +
    "slowly. You can keep waiting, or go back and try again later."
  );
}

/**
 * Where a video should resume when the learner comes back to it.
 *
 * Back unmounts the player, so returning would otherwise restart the
 * lesson. Resume from the saved position — unless it was within a
 * second of the end, when watching again should start from the top.
 */
export function resumePoint(saved: number, duration: number): number {
  if (!Number.isFinite(saved) || saved <= 0) return 0;
  if (Number.isFinite(duration) && saved >= duration - 1) return 0;
  return saved;
}

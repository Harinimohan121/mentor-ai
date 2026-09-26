/**
 * The rules a video poller has to get right, separated from the timer
 * that runs them.
 *
 * A poller that gets any of these wrong is worse than no poller, and
 * they are exactly the parts that are awkward to test through a React
 * effect — so they live here as plain functions:
 *
 *   It stops on ready or failed. Not "slows down" — stops.
 *   It gives up eventually, rather than asking forever into a void.
 *   One unreachable server is not a reason to give up; several are.
 *   A job the server has never heard of will never appear, so waiting
 *   for it is pointless and it stops at once.
 *
 * Nothing here can start a render. Polling asks how a job is getting
 * on, and the endpoint it asks does no work, so none of these decisions
 * can create a duplicate job.
 */

import type { VideoJobPoll } from "../api/mentorApi";
import type { LessonVideo } from "../api/types";

export const POLL_INTERVAL_MS = 1500;

// Long enough for a real lesson to render on a slow machine, short
// enough that a genuinely stuck job stops asking within a few minutes.
export const GIVE_UP_AFTER_MS = 4 * 60 * 1000;

// A dropped request, a backend restarting, a laptop waking up. Any of
// these can fail one poll and succeed on the next.
export const MAX_CONSECUTIVE_FAILURES = 4;

/**
 * Why the browser stopped waiting. All three are client-side decisions:
 * the job itself may still be running, which is why resuming is offered
 * and is safe.
 */
export type StallReason = "timeout" | "unreachable" | "unknown";

export function isSettled(video: LessonVideo | null): boolean {
  return video?.status === "ready" || video?.status === "failed";
}

/** Whether there is still any point in asking again. */
export function shouldPoll(
  video: LessonVideo | null,
  stalled: StallReason | null,
): boolean {
  return video !== null && !isSettled(video) && stalled === null;
}

export interface PollOutcome {
  video: LessonVideo;
  /** Consecutive transport failures, reset by any successful answer. */
  failures: number;
  stalled: StallReason | null;
}

/**
 * Fold one poll result into the state the hook keeps.
 *
 * The video is only ever replaced by something the server actually
 * sent. A failure to reach the server does not invent a status, because
 * "we could not ask" and "the render failed" are different facts and
 * the learner is told different things about them.
 */
export function applyPoll(
  poll: VideoJobPoll,
  current: LessonVideo,
  failures: number,
): PollOutcome {
  if (poll.kind === "job") {
    return { video: poll.video, failures: 0, stalled: null };
  }

  if (poll.kind === "unknown") {
    return { video: current, failures: 0, stalled: "unknown" };
  }

  const next = failures + 1;
  return {
    video: current,
    failures: next,
    stalled: next >= MAX_CONSECUTIVE_FAILURES ? "unreachable" : null,
  };
}

/** True once this wait has run longer than anyone should be asked to. */
export function timedOut(startedAt: number, now: number): boolean {
  return now - startedAt > GIVE_UP_AFTER_MS;
}

/** What to tell the learner when the browser stops waiting. */
export const STALL_MESSAGE: Record<StallReason, string> = {
  timeout:
    "The video is taking longer than expected. It may still be rendering — " +
    "everything else in this lesson is ready to use.",
  unreachable:
    "Mentor can't reach the learning service to check on the video. The " +
    "rest of the lesson is ready to use.",
  unknown:
    "Mentor no longer has a record of this video, usually because the " +
    "service restarted. The rest of the lesson is ready to use.",
};

/** A resume is only worth offering when the job might still be alive. */
export function canResume(reason: StallReason): boolean {
  return reason !== "unknown";
}

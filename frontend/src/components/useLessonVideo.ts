import { useCallback, useEffect, useRef, useState } from "react";
import { fetchVideoJob } from "../api/mentorApi";
import type { LessonVideo } from "../api/types";
import {
  POLL_INTERVAL_MS,
  applyPoll,
  isSettled,
  shouldPoll,
  timedOut,
} from "../lib/videoPolling";
import type { StallReason } from "../lib/videoPolling";

/**
 * Follows one lesson's video until it settles.
 *
 * The backend returns a queued job so the learner can start reading
 * while the video renders. This drives the timer; the rules about when
 * to stop live in lib/videoPolling.ts, where they can be tested without
 * a clock.
 *
 * Polling cannot cause a render. /video-jobs only reports, so however
 * many times this asks, no second job is created for the same lesson.
 */

export interface LessonVideoState {
  video: LessonVideo | null;
  /** Still queued or rendering, and still being asked about. */
  waiting: boolean;
  /** Why the browser stopped waiting, or null if it has not. */
  stalled: StallReason | null;
  /** Start asking again. Safe: it reads the job, it never submits one. */
  resume: () => void;
}

export function useLessonVideo(initial: LessonVideo | null): LessonVideoState {
  const [video, setVideo] = useState(initial);
  const [stalled, setStalled] = useState<StallReason | null>(null);
  const startedAt = useRef(Date.now());
  const failures = useRef(0);

  // A new job means a new wait: reset the value, the clock and the
  // failure count together, or a previous lesson's bad run would count
  // against this one.
  useEffect(() => {
    setVideo(initial);
    setStalled(null);
    startedAt.current = Date.now();
    failures.current = 0;
  }, [initial]);

  const resume = useCallback(() => {
    startedAt.current = Date.now();
    failures.current = 0;
    setStalled(null);
  }, []);

  useEffect(() => {
    if (!shouldPoll(video, stalled)) return;
    // Narrowed by shouldPoll, which is the one place the condition lives.
    const current = video as LessonVideo;

    let cancelled = false;

    const timer = window.setTimeout(async () => {
      if (timedOut(startedAt.current, Date.now())) {
        if (!cancelled) setStalled("timeout");
        return;
      }

      const poll = await fetchVideoJob(current.job_id);
      if (cancelled) return;

      const outcome = applyPoll(poll, current, failures.current);
      failures.current = outcome.failures;
      if (outcome.video !== current) setVideo(outcome.video);
      if (outcome.stalled) setStalled(outcome.stalled);
    }, POLL_INTERVAL_MS);

    // Unmounting, or switching to another lesson, must leave no timer
    // running against a job nobody is watching.
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [video, stalled]);

  return {
    video,
    waiting: video !== null && !isSettled(video) && stalled === null,
    stalled,
    resume,
  };
}

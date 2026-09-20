import { useEffect, useRef, useState } from "react";
import { fetchVideoJob } from "../api/mentorApi";
import type { LessonVideo } from "../api/types";

/**
 * Follows one lesson's video until it settles.
 *
 * The backend returns a queued job so the learner can start reading
 * while the video renders. This polls that job, and stops the moment
 * there is nothing left to wait for.
 *
 * Three rules it is built around, because a poller that gets any of
 * them wrong is worse than no poller:
 *
 *   It stops on ready or failed. Not "slows down" — stops.
 *   It gives up eventually, rather than asking forever into a void.
 *   It cancels on unmount, so switching lessons cannot leave a timer
 *   running against a job nobody is watching.
 */

const POLL_INTERVAL_MS = 1500;

// Long enough for a real lesson to render on a slow machine, short
// enough that a genuinely stuck job stops asking within a few minutes.
const GIVE_UP_AFTER_MS = 4 * 60 * 1000;

const TIMED_OUT: Pick<LessonVideo, "status" | "error"> = {
  status: "failed",
  error:
    "The video is taking longer than expected. The rest of the lesson is " +
    "ready to use.",
};

export function useLessonVideo(initial: LessonVideo | null): LessonVideo | null {
  const [video, setVideo] = useState(initial);
  const startedAt = useRef(Date.now());

  // A new job means a new wait: reset both the value and the clock.
  useEffect(() => {
    setVideo(initial);
    startedAt.current = Date.now();
  }, [initial?.job_id, initial]);

  useEffect(() => {
    if (!video || video.status === "ready" || video.status === "failed") {
      return;
    }

    let cancelled = false;

    const timer = window.setTimeout(async () => {
      if (Date.now() - startedAt.current > GIVE_UP_AFTER_MS) {
        if (!cancelled) setVideo({ ...video, ...TIMED_OUT });
        return;
      }

      const latest = await fetchVideoJob(video.job_id);
      if (cancelled) return;

      // A job the server no longer knows about is not worth waiting
      // for — usually a restart, and the learner can do nothing about
      // it except carry on with the rest of the lesson.
      setVideo(latest ?? { ...video, ...TIMED_OUT });
    }, POLL_INTERVAL_MS);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [video]);

  return video;
}

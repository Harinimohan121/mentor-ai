/**
 * Waiting for a lesson without waiting on one long request.
 *
 * POST /learn/jobs answers at once with a handle; this polls it until
 * the lesson is ready, reporting each stage the backend says it has
 * reached. The whole thing is one promise, so it slots into the request
 * gate exactly where the single long /learn call used to — the gate
 * still decides whether the result may land, still owns the deadline,
 * and still aborts the old request when a new one starts.
 *
 * What an abort does here is the one addition: it also tells the server
 * to stop, so a lesson the learner walked away from stops spending model
 * calls at its next stage instead of running to the end unseen.
 *
 * The dependencies are passed in so the rules can be tested with a fake
 * server whose answers arrive in an order the test chooses.
 */

import {
  MentorApiError,
  TIMED_OUT_MESSAGE,
  TIMED_OUT_REASON,
  cancelLearningJob,
  fetchLearningJob,
  startLearningJob,
} from "../api/mentorApi.ts";
import type {
  LearningJob,
  LearningSession,
  LearningStage,
} from "../api/types";

/** How often to ask. Stages last seconds, so faster buys nothing. */
export const LESSON_POLL_MS = 1200;

/** Consecutive failed polls tolerated before giving up. */
export const MAX_POLL_FAILURES = 5;

/** What the loading screen is told after each poll. */
export interface LessonProgress {
  stage: LearningStage | null;
  completed: LearningStage[];
}

export interface JobClient {
  start(prompt: string, signal: AbortSignal): Promise<LearningJob>;
  poll(jobId: string, signal: AbortSignal): Promise<LearningJob>;
  cancel(jobId: string): void | Promise<void>;
  sleep(ms: number, signal: AbortSignal): Promise<void>;
}

export const INTERRUPTED_MESSAGE =
  "Mentor lost track of this lesson — the service may have restarted. " +
  "Please try again.";

export const SUPERSEDED_MESSAGE =
  "This lesson was stopped because a newer one was requested.";

/** The error an aborted wait turns into, matching the API client's. */
export function abortError(signal: AbortSignal): MentorApiError {
  const timedOut = signal.reason === TIMED_OUT_REASON;
  return new MentorApiError(
    timedOut ? TIMED_OUT_MESSAGE : "Request cancelled.",
    null,
    undefined,
    timedOut ? "TIMED_OUT" : "CANCELLED",
    timedOut,
  );
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) return reject(abortError(signal));
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(abortError(signal));
    };
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

export const defaultClient: JobClient = {
  start: startLearningJob,
  poll: fetchLearningJob,
  cancel: cancelLearningJob,
  sleep,
};

/**
 * Start a lesson and resolve with it once it is ready.
 *
 * Rejects with a MentorApiError in every other case: the backend's own
 * failure (carrying its code and whether to retry), an interrupted job,
 * a server that stopped answering, or — when `signal` aborts — the
 * same CANCELLED / TIMED_OUT error the API client throws, which the gate
 * already knows how to treat.
 */
export async function prepareLesson(
  prompt: string,
  signal: AbortSignal,
  onProgress: (progress: LessonProgress) => void,
  client: JobClient = defaultClient,
  intervalMs: number = LESSON_POLL_MS,
): Promise<LearningSession> {
  let job = await client.start(prompt, signal);

  // From here on there is a job on the server. If the learner leaves,
  // say so — once — so it stops at its next stage.
  const stopServer = () => void client.cancel(job.job_id);
  if (signal.aborted) {
    stopServer();
    throw abortError(signal);
  }
  signal.addEventListener("abort", stopServer, { once: true });

  try {
    let failures = 0;
    for (;;) {
      if (signal.aborted) throw abortError(signal);
      onProgress({ stage: job.stage, completed: [...job.stages_completed] });

      if (job.status === "ready" && job.session) return job.session;
      if (job.status === "failed") {
        const failure = job.failure;
        throw new MentorApiError(
          failure?.message ?? "We couldn't create this learning session. Please try again.",
          503,
          undefined,
          (failure?.code as MentorApiError["code"]) ?? null,
          failure?.retryable ?? true,
        );
      }
      if (job.status === "cancelled") {
        // Not by this tab — this tab's own cancel arrives as an abort
        // above. Another tab asked for something else.
        throw new MentorApiError(SUPERSEDED_MESSAGE, null, undefined, null, true);
      }

      await client.sleep(intervalMs, signal);

      try {
        job = await client.poll(job.job_id, signal);
        failures = 0;
      } catch (error) {
        if (signal.aborted) throw abortError(signal);
        if (!(error instanceof MentorApiError)) throw error;
        if (error.status === 404) {
          throw new MentorApiError(INTERRUPTED_MESSAGE, 404, error.detail, null, true);
        }
        if (error.unauthenticated) throw error;
        failures += 1;
        if (failures >= MAX_POLL_FAILURES) throw error;
      }
    }
  } finally {
    signal.removeEventListener("abort", stopServer);
  }
}

// ---------------------------------------------------------------- display

/**
 * The stages the loading screen lists, in the order they happen.
 *
 * "finishing" — storing the assessment, asking for the video — is left
 * off: it takes a moment, and listing it would add a line that is never
 * visibly in progress.
 */
export const STAGE_LABELS: ReadonlyArray<readonly [LearningStage, string]> = [
  ["analyzing", "Working out which concept you're asking about"],
  ["explaining", "Writing an explanation pitched at your level"],
  ["planning", "Planning how to teach it"],
  ["visualizing", "Designing the visual lesson"],
  ["assessing", "Writing questions to check your understanding"],
];

export type StageState = "done" | "active" | "pending";

/**
 * How one stage is shown. Only ever what the backend reported.
 *
 * Done when the backend has moved past it; active when it is the stage
 * the backend says is running; pending otherwise — including before the
 * first answer arrives, when nothing is known.
 */
export function stageState(
  stage: LearningStage,
  progress: LessonProgress | null,
): StageState {
  if (!progress) return "pending";
  if (progress.completed.includes(stage)) return "done";
  if (progress.stage === stage) return "active";
  // Everything listed is behind the unlisted final stage.
  if (progress.stage === "finishing") return "done";
  return "pending";
}

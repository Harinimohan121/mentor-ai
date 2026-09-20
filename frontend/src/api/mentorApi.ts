/**
 * The only place the browser talks to the Mentor API.
 *
 * Components never fetch directly, and nothing here interprets a
 * response beyond turning failures into messages a learner can read.
 * No grading, no concept detection, no model calls happen in the
 * browser — the backend owns all of that.
 */

import type {
  AdaptationOutcome,
  LearningSession,
  LearnRequest,
  LessonVideo,
  RespondRequest,
} from "./types";

const BASE_URL = (
  import.meta.env.VITE_MENTOR_API_URL ?? "http://127.0.0.1:8000"
).replace(/\/$/, "");

/** A failure already phrased for the learner, with detail kept for the console. */
export class MentorApiError extends Error {
  readonly detail: string | undefined;

  constructor(message: string, detail?: string) {
    super(message);
    this.name = "MentorApiError";
    this.detail = detail;
  }
}

async function post<TRequest, TResponse>(
  path: string,
  body: TRequest,
  failureMessage: string,
): Promise<TResponse> {
  let response: Response;

  try {
    response = await fetch(`${BASE_URL}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch (cause) {
    // fetch only rejects for transport problems: server down, DNS, CORS.
    console.error(`Mentor API unreachable at ${BASE_URL}${path}`, cause);
    throw new MentorApiError(
      "Mentor couldn't connect to the learning service. Check that it's running, then try again.",
      String(cause),
    );
  }

  if (!response.ok) {
    // FastAPI puts the reason in `detail`; it is developer-facing and
    // can carry a Python exception string, so it goes to the console
    // rather than the screen.
    const detail = await response.text().catch(() => "");
    console.error(`Mentor API ${response.status} on ${path}`, detail);
    throw new MentorApiError(failureMessage, detail);
  }

  try {
    return (await response.json()) as TResponse;
  } catch (cause) {
    console.error(`Mentor API sent an unreadable response for ${path}`, cause);
    throw new MentorApiError(
      "Mentor sent back something we couldn't read. Please try again.",
      String(cause),
    );
  }
}

/**
 * Start a learning session from the learner's own words.
 *
 * The prompt is sent exactly as typed. The frontend does not decide what
 * concept it is about — the Concept Analysis Agent does.
 */
export function startLearning(
  learnerId: string,
  prompt: string,
): Promise<LearningSession> {
  const request: LearnRequest = { learner_id: learnerId, prompt };
  return post<LearnRequest, LearningSession>(
    "/learn",
    request,
    "We couldn't create this learning session. Please try again.",
  );
}

/**
 * Submit a completed assessment for marking, grading and adaptation.
 *
 * Every answer goes in one request, because one sitting is one learning
 * attempt: sending them one at a time would record five attempts and let
 * the length of the question set drive the learner's mastery estimate.
 *
 * The session objects go back untouched, exactly as /learn returned them.
 * The assessment itself does not: the browser never received its answer
 * key, so the submission names it by handle and the server looks it up.
 */
export function submitAssessment(
  request: RespondRequest,
): Promise<AdaptationOutcome> {
  return post<RespondRequest, AdaptationOutcome>(
    "/learn/respond",
    request,
    "We couldn't evaluate your answers. Please try again.",
  );
}

/**
 * Ask how a lesson's video is getting on.
 *
 * Asking is not requesting: this never causes a render, so polling it
 * is safe. It returns null rather than throwing when the job is unknown
 * — usually a server restart — so the caller can stop waiting instead of
 * showing an error for something the learner cannot act on.
 */
export async function fetchVideoJob(
  jobId: string,
): Promise<LessonVideo | null> {
  try {
    const response = await fetch(`${BASE_URL}/video-jobs/${encodeURIComponent(jobId)}`);
    if (!response.ok) return null;
    return (await response.json()) as LessonVideo;
  } catch (cause) {
    console.error(`Mentor API unreachable while polling job ${jobId}`, cause);
    return null;
  }
}

/**
 * Turn the API's video path into something a <video> element can load.
 *
 * The backend returns a path rather than a full URL, because where it is
 * serving from is not its business to guess. This is the only place the
 * two are joined, so moving videos to another host later is a change
 * here and nowhere else.
 */
export function videoSrc(videoUrl: string): string {
  return videoUrl.startsWith("http") ? videoUrl : `${BASE_URL}${videoUrl}`;
}

export const apiBaseUrl = BASE_URL;

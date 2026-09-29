/**
 * The only place the browser talks to the Mentor API.
 *
 * Components never fetch directly, and nothing here interprets a
 * response beyond turning failures into messages a learner can read.
 * No grading, no concept detection, no model calls happen in the
 * browser — the backend owns all of that.
 *
 * Every protected request carries the Supabase access token, attached
 * here and nowhere else. Note what is NOT sent with it: a learner id.
 * The browser used to name whose progress a request touched, which
 * meant the caller chose. The backend now takes that from the token it
 * verifies, so there is nothing to send and nothing to forge.
 *
 * The token is fetched per request rather than cached, because
 * `getSession()` refreshes an expired one before handing it back — so a
 * tab left open overnight recovers on its next request instead of
 * failing with a 401 nobody can explain.
 */

// Explicit extension: this module is also loaded directly by Node's
// test runner, which does not guess one. Vite resolves it unchanged.
import { accessToken } from "../lib/supabase.ts";
import type {
  AdaptationOutcome,
  LearnerProfileView,
  LearningJob,
  LearningSession,
  LearnRequest,
  LessonEvaluation,
  LessonVideo,
  RespondRequest,
  VisualLesson,
} from "./types";

// `import.meta.env` is always there under Vite; the optional chain is
// for anything else that loads this module, such as the render tests,
// where the default is the right answer anyway.
const BASE_URL = (
  import.meta.env?.VITE_MENTOR_API_URL ?? "http://127.0.0.1:8000"
).replace(/\/$/, "");

/**
 * A failure already phrased for the learner, with detail kept for the
 * console.
 *
 * `status` is the HTTP code, or null when the request never reached the
 * server. Callers branch on it to tell apart the two failures a learner
 * has to handle differently: a 404 from /learn/respond means the
 * assessment is no longer on the server and retrying will never work,
 * while a 500 or a transport error may well succeed on a second try.
 */
export class MentorApiError extends Error {
  readonly detail: string | undefined;
  readonly status: number | null;
  /**
   * The backend's failure code — UPSTREAM_TEMPORARY, UPSTREAM_QUOTA and
   * so on — or null when there was none: a transport failure, an
   * aborted request, or an older error shape. Mentor's own vocabulary,
   * never the model provider's.
   */
  readonly code: FailureCode | null;
  /** Whether the backend says sending the same request again could work. */
  readonly retryable: boolean | null;

  constructor(
    message: string,
    status: number | null,
    detail?: string,
    code: FailureCode | null = null,
    retryable: boolean | null = null,
  ) {
    super(message);
    this.name = "MentorApiError";
    this.status = status;
    this.detail = detail;
    this.code = code;
    this.retryable = retryable;
  }

  /** True when the server was never reached: down, DNS, CORS, offline. */
  get unreachable(): boolean {
    return this.status === null;
  }

  /** True when the backend did not accept this session. */
  get unauthenticated(): boolean {
    return this.status === 401;
  }
}

/** The codes the backend's failure contract can carry. */
export type FailureCode =
  | "UPSTREAM_TEMPORARY"
  | "UPSTREAM_QUOTA"
  | "UPSTREAM_INVALID_OUTPUT"
  | "CONFIGURATION"
  | "INVALID_REQUEST"
  | "INTERNAL"
  | "CANCELLED"
  | "TIMED_OUT";

interface FailureBody {
  code: FailureCode;
  message: string;
  retryable: boolean;
}

/**
 * The backend's structured failure, if the body carries one.
 *
 * `{"detail": {"code", "message", "retryable"}}`. Anything else — a 401's
 * plain string, an older error, HTML from a proxy — yields null and is
 * handled by status alone. The message in the body is the backend's own
 * fixed sentence, written to be shown, so it is safe to display; the raw
 * text of anything else never is.
 */
export function readFailure(raw: string): FailureBody | null {
  try {
    const detail = (JSON.parse(raw) as { detail?: unknown }).detail;
    if (
      detail &&
      typeof detail === "object" &&
      typeof (detail as FailureBody).code === "string" &&
      typeof (detail as FailureBody).message === "string" &&
      typeof (detail as FailureBody).retryable === "boolean"
    ) {
      return detail as FailureBody;
    }
  } catch {
    // Not JSON, or not ours.
  }
  return null;
}

/**
 * What a 401 means to a learner.
 *
 * Almost always a session that expired or was signed out in another
 * tab, and never something they can fix by retrying — so the message
 * says what to do rather than inviting another attempt.
 */
export const SIGNED_OUT =
  "Your session has ended. Sign in again to carry on.";

/**
 * The correlation id of the most recent request.
 *
 * The backend tags every request with one and returns it on
 * X-Correlation-Id, which is how a demo can point at a line in the
 * server log and say "that is this click". It identifies a request and
 * nothing about the learner, so it is safe to show.
 */
let lastCorrelationId: string | null = null;

export function correlationId(): string | null {
  return lastCorrelationId;
}

function remember(response: Response): void {
  const id = response.headers.get("X-Correlation-Id");
  if (id) lastCorrelationId = id;
}

/**
 * Where the access token comes from.
 *
 * A seam, matching the ones the backend uses for its job runner,
 * storage and voice: production installs the real source once, a test
 * installs a fake, and nothing in between knows which is in place. It
 * exists because the alternative — asserting on a header by driving a
 * real auth client — would make a test about this module into a test
 * about Supabase.
 */
type TokenSource = () => Promise<string | null>;

let tokenSource: TokenSource = accessToken;

export function useTokenSource(replacement: TokenSource): TokenSource {
  const previous = tokenSource;
  tokenSource = replacement;
  return previous;
}

/**
 * The headers a protected request needs.
 *
 * A missing token is not turned into an error here. The request goes
 * without one and the backend answers 401, which is the same answer it
 * gives an expired or forged token — one path, one behaviour, and no
 * chance of the browser deciding on its own that a request would have
 * been allowed.
 *
 * Note what is absent: no learner id, no user id, no email. The only
 * thing identifying the caller is a signature the backend can verify.
 */
export async function authorized(
  extra: Record<string, string> = {},
): Promise<Record<string, string>> {
  const token = await tokenSource();
  return token ? { ...extra, Authorization: `Bearer ${token}` } : extra;
}

async function post<TRequest, TResponse>(
  path: string,
  body: TRequest,
  failureMessage: string,
  signal?: AbortSignal,
): Promise<TResponse> {
  return send<TResponse>("POST", path, failureMessage, signal, body);
}

async function get<TResponse>(
  path: string,
  failureMessage: string,
  signal?: AbortSignal,
): Promise<TResponse> {
  return send<TResponse>("GET", path, failureMessage, signal);
}

async function send<TResponse>(
  method: "GET" | "POST",
  path: string,
  failureMessage: string,
  signal?: AbortSignal,
  body?: unknown,
): Promise<TResponse> {
  let response: Response;

  try {
    response = await fetch(`${BASE_URL}${path}`, {
      method,
      headers: await authorized(
        body === undefined ? {} : { "Content-Type": "application/json" },
      ),
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
  } catch (cause) {
    // Aborted on purpose — the learner went Home, or the wait ran out.
    // Not a connection problem, and not reported as one.
    if (signal?.aborted) {
      const timedOut = signal.reason === TIMED_OUT_REASON;
      throw new MentorApiError(
        timedOut ? TIMED_OUT_MESSAGE : "Request cancelled.",
        null,
        undefined,
        timedOut ? "TIMED_OUT" : "CANCELLED",
        timedOut,
      );
    }
    // fetch only rejects for transport problems: server down, DNS, CORS.
    console.error(`Mentor API unreachable at ${BASE_URL}${path}`, cause);
    throw new MentorApiError(
      "Mentor couldn't connect to the learning service. Check that it's running, then try again.",
      null,
      String(cause),
    );
  }

  remember(response);

  if (!response.ok) {
    // FastAPI puts the reason in `detail`; it is developer-facing and
    // can carry a Python exception string, so it goes to the console
    // rather than the screen.
    const detail = await response.text().catch(() => "");
    console.error(`Mentor API ${response.status} on ${path}`, detail);
    const failure = response.status === 401 ? null : readFailure(detail);
    throw new MentorApiError(
      response.status === 401
        ? SIGNED_OUT
        : failure?.message ?? failureMessage,
      response.status,
      detail,
      failure?.code ?? null,
      failure?.retryable ?? null,
    );
  }

  try {
    return (await response.json()) as TResponse;
  } catch (cause) {
    console.error(`Mentor API sent an unreadable response for ${path}`, cause);
    throw new MentorApiError(
      "Mentor sent back something we couldn't read. Please try again.",
      response.status,
      String(cause),
    );
  }
}

/**
 * Start a learning session from the learner's own words.
 *
 * The prompt is sent exactly as typed. The frontend does not decide what
 * concept it is about — the Concept Analysis Agent does — and it does
 * not decide whose session this is either: that comes from the token.
 */
/** Marks an abort that happened because the wait ran out. */
export const TIMED_OUT_REASON = "mentor:timed-out";

export const TIMED_OUT_MESSAGE =
  "Mentor is taking much longer than usual to prepare this lesson. Please try again.";

export function startLearning(
  prompt: string,
  signal?: AbortSignal,
): Promise<LearningSession> {
  const request: LearnRequest = { prompt };
  return post<LearnRequest, LearningSession>(
    "/learn",
    request,
    "We couldn't create this learning session. Please try again.",
    signal,
  );
}

/**
 * Start preparing a lesson, and get a handle back at once.
 *
 * The same pipeline as startLearning, run on the server's worker rather
 * than inside this request — so this answers in milliseconds with a job
 * the browser then polls, instead of holding the connection open for the
 * forty seconds the lesson takes. Nothing about the lesson is faster;
 * knowing it has started, and what stage it is at, is.
 */
export function startLearningJob(
  prompt: string,
  signal?: AbortSignal,
): Promise<LearningJob> {
  const request: LearnRequest = { prompt };
  return post<LearnRequest, LearningJob>(
    "/learn/jobs",
    request,
    "We couldn't start preparing this lesson. Please try again.",
    signal,
  );
}

/**
 * How a lesson being prepared is getting on. Asking starts nothing.
 *
 * A 404 means the server has no such job — it restarted, and the job
 * with it — which the caller reports as an interrupted lesson.
 */
export function fetchLearningJob(
  jobId: string,
  signal?: AbortSignal,
): Promise<LearningJob> {
  return get<LearningJob>(
    `/learn/jobs/${encodeURIComponent(jobId)}`,
    "We couldn't check on your lesson. Please try again.",
    signal,
  );
}

/**
 * Tell the server the learner has moved on. Best-effort, never throws.
 *
 * The model call in flight finishes regardless; this stops the ones
 * after it. Nothing on screen waits for the answer.
 */
export async function cancelLearningJob(jobId: string): Promise<void> {
  try {
    await post<Record<string, never>, LearningJob>(
      `/learn/jobs/${encodeURIComponent(jobId)}/cancel`,
      {},
      "",
    );
  } catch {
    // Already finished, already gone, or unreachable — none of which the
    // learner needs to hear about.
  }
}

/**
 * The signed-in learner's progress, concept by concept.
 *
 * Nothing identifies the learner but the token: there is no id to send,
 * so there is none to change. Fetched each time the profile opens, so
 * it reflects the last assessment rather than a copy kept here.
 */
export function fetchProfile(signal?: AbortSignal): Promise<LearnerProfileView> {
  return get<LearnerProfileView>(
    "/profile",
    "We couldn't load your profile. Please try again.",
    signal,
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
 *
 * Submitting the same handle twice is safe — the backend replays the
 * first outcome rather than recording a second attempt — but that is a
 * safety net for a retry the learner asked for, not licence to resend.
 */
export function submitAssessment(
  request: RespondRequest,
  signal?: AbortSignal,
): Promise<AdaptationOutcome> {
  return post<RespondRequest, AdaptationOutcome>(
    "/learn/respond",
    request,
    "We couldn't evaluate your answers. Please try again.",
    signal,
  );
}

/**
 * Run the backend's deterministic structural checks over one lesson.
 *
 * A development and demonstration aid. It touches no learner state and
 * returns named checks rather than a score, which is why the panel that
 * shows it never adds one up.
 */
export function evaluateLesson(lesson: VisualLesson): Promise<LessonEvaluation> {
  return post<VisualLesson, LessonEvaluation>(
    "/evaluation/lesson",
    lesson,
    "The evaluation checks couldn't be run.",
  );
}

/**
 * What one poll of a video job found.
 *
 * Three answers, not two, because they call for three different
 * behaviours. A job the server has never heard of will never appear, so
 * waiting is pointless; a server that could not be reached may be back
 * on the next tick, so one failure is not a reason to give up.
 */
export type VideoJobPoll =
  | { kind: "job"; video: LessonVideo }
  | { kind: "unknown" }
  | { kind: "unreachable" };

/**
 * Ask how a lesson's video is getting on.
 *
 * Asking is not requesting: this endpoint never starts a render, so
 * polling it cannot create work or duplicate a job.
 */
export async function fetchVideoJob(jobId: string): Promise<VideoJobPoll> {
  let response: Response;

  try {
    response = await fetch(
      `${BASE_URL}/video-jobs/${encodeURIComponent(jobId)}`,
      { headers: await authorized() },
    );
  } catch (cause) {
    console.error(`Mentor API unreachable while polling job ${jobId}`, cause);
    return { kind: "unreachable" };
  }

  remember(response);

  // 404 is the server saying it has no such job — usually a restart, or
  // a job belonging to somebody else, which is deliberately the same
  // answer.
  if (response.status === 404) return { kind: "unknown" };
  // A signed-out session will not recover by polling harder.
  if (response.status === 401) return { kind: "unknown" };
  if (!response.ok) return { kind: "unreachable" };

  try {
    return { kind: "job", video: (await response.json()) as LessonVideo };
  } catch (cause) {
    console.error(`Unreadable job response for ${jobId}`, cause);
    return { kind: "unreachable" };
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

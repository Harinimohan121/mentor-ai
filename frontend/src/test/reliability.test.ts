/**
 * When the model is slow, or fails, or the learner stops waiting.
 *
 * The request gate is tested with promises the test resolves by hand, so
 * the order things finish in is chosen rather than hoped for — which is
 * the whole point, since the bugs here are all about a slow answer
 * arriving after something newer.
 */

import assert from "node:assert/strict";
import test from "node:test";

import {
  MentorApiError,
  TIMED_OUT_REASON,
  readFailure,
  startLearning,
  useTokenSource,
} from "../api/mentorApi.ts";
import { describeLearnFailure, isCancellation } from "../lib/failures.ts";
import {
  LEARN_TIMEOUT_MS,
  SLOW_AFTER_SECONDS,
  isSlow,
  loadingNote,
  showsHome,
} from "../lib/navigation.ts";
import { RequestGate, guarded } from "../lib/requests.ts";
import { harness } from "./buildHarness.mjs";

type Harness = {
  renderLoading: () => string;
  renderStartError: (title: string, message: string, withRetry: boolean) => string;
};

const view = (await harness()) as Harness;

/** A promise the test settles when it chooses. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((ok, fail) => {
    resolve = ok;
    reject = fail;
  });
  return { promise, resolve, reject };
}

function apiError(code: string, message: string, retryable: boolean, status = 503) {
  return new MentorApiError(message, status, "", code as never, retryable);
}

// ------------------------------------------------------------ the gate

test("a result that arrives after Home is stale and changes nothing", async () => {
  const gate = new RequestGate();
  const pending = deferred<string>();

  const running = guarded(gate, () => pending.promise);
  gate.cancel(); // the learner pressed Home
  pending.resolve("the old lesson");

  assert.deepEqual(await running, { status: "stale" });
});

test("a late failure cannot overwrite a newer success", async () => {
  // A starts, the learner retries, B succeeds, THEN A's failure lands.
  const gate = new RequestGate();
  const a = deferred<string>();
  const b = deferred<string>();

  const first = guarded(gate, () => a.promise);
  const second = guarded(gate, () => b.promise);

  b.resolve("lesson B");
  assert.deepEqual(await second, { status: "ok", value: "lesson B" });

  a.reject(apiError("UPSTREAM_TEMPORARY", "timed out", true));
  assert.deepEqual(await first, { status: "stale" });
});

test("a late success cannot overwrite a newer one either", async () => {
  const gate = new RequestGate();
  const a = deferred<string>();
  const b = deferred<string>();

  const first = guarded(gate, () => a.promise);
  const second = guarded(gate, () => b.promise);

  b.resolve("lesson B");
  a.resolve("lesson A");

  assert.equal((await second).status, "ok");
  assert.deepEqual(await first, { status: "stale" });
});

test("starting a new request aborts the old fetch", async () => {
  const gate = new RequestGate();
  let oldSignal: AbortSignal | undefined;
  const never = new Promise<string>(() => {});

  void guarded(gate, (signal) => {
    oldSignal = signal;
    return never;
  });
  void guarded(gate, () => never);

  assert.equal(oldSignal?.aborted, true);
});

test("the gate reports a request in flight, so a double click is refused", async () => {
  const gate = new RequestGate();
  const pending = deferred<string>();

  assert.equal(gate.pending, false);
  const running = guarded(gate, () => pending.promise);
  assert.equal(gate.pending, true, "a second submit would be let through");

  pending.resolve("done");
  await running;
  assert.equal(gate.pending, false);
});

test("Home frees the gate so a new request can start", () => {
  const gate = new RequestGate();
  void guarded(gate, () => new Promise(() => {}));
  gate.cancel();
  assert.equal(gate.pending, false);
});

test("the wait gives up after its deadline, as a timeout", async () => {
  const gate = new RequestGate();
  const result = await guarded(
    gate,
    (signal) =>
      new Promise((_, reject) => {
        signal.addEventListener("abort", () => {
          reject(
            new MentorApiError("too long", null, undefined,
              signal.reason === TIMED_OUT_REASON ? "TIMED_OUT" : "CANCELLED", true),
          );
        });
      }),
    20,
  );

  assert.equal(result.status, "failed");
  if (result.status !== "failed") return;
  assert.equal((result.error as MentorApiError).code, "TIMED_OUT");
});

test("the browser's deadline is bounded and longer than a normal lesson", () => {
  assert.ok(LEARN_TIMEOUT_MS >= 120_000, "shorter than a slow-but-fine lesson");
  assert.ok(LEARN_TIMEOUT_MS <= 300_000, "long enough to look frozen");
});

// ------------------------------------------------------- the contract

test("the backend's failure body is read, and only when it is really ours", () => {
  assert.deepEqual(
    readFailure(JSON.stringify({ detail: {
      code: "UPSTREAM_TEMPORARY", message: "try again", retryable: true,
    } })),
    { code: "UPSTREAM_TEMPORARY", message: "try again", retryable: true },
  );
  assert.equal(readFailure(JSON.stringify({ detail: "Not authenticated." })), null);
  assert.equal(readFailure("<html>502 Bad Gateway</html>"), null);
  assert.equal(readFailure(""), null);
});

test("a 503 from /learn arrives as a coded, retryable error", async () => {
  const restore = useTokenSource(async () => "a-token");
  const host = globalThis as { fetch?: unknown };
  const previous = host.fetch;
  host.fetch = async () => ({
    ok: false, status: 503,
    headers: new Map() as unknown as Headers,
    text: async () => JSON.stringify({ detail: {
      code: "UPSTREAM_TEMPORARY",
      message: "Mentor couldn't reach its AI service just now. Please try again in a moment.",
      retryable: true,
    } }),
  }) as unknown as Response;

  try {
    await startLearning("binary search");
    assert.fail("expected a failure");
  } catch (error) {
    assert.ok(error instanceof MentorApiError);
    assert.equal(error.code, "UPSTREAM_TEMPORARY");
    assert.equal(error.retryable, true);
    assert.match(error.message, /try again/);
  } finally {
    host.fetch = previous;
    useTokenSource(restore);
  }
});

type Headers = { get(name: string): string | null };

test("an aborted request is a cancellation, not a connection problem", async () => {
  const restore = useTokenSource(async () => "a-token");
  const host = globalThis as { fetch?: unknown };
  const previous = host.fetch;
  // Faithful to real fetch: a signal that is already aborted rejects at
  // once, and one aborted later rejects when it fires.
  host.fetch = async (_url: string, init?: RequestInit) =>
    new Promise((_, reject) => {
      const abort = () => reject(new DOMException("aborted", "AbortError"));
      if (init?.signal?.aborted) return abort();
      init?.signal?.addEventListener("abort", abort);
    });

  const controller = new AbortController();
  try {
    const running = startLearning("binary search", controller.signal);
    controller.abort();
    await running;
    assert.fail("expected a cancellation");
  } catch (error) {
    assert.ok(isCancellation(error));
    assert.ok(!(error as MentorApiError).message.includes("connect"));
  } finally {
    host.fetch = previous;
    useTokenSource(restore);
  }
});

// ------------------------------------------------------- what is shown

test("a temporary failure offers a retry", () => {
  const view_ = describeLearnFailure(
    apiError("UPSTREAM_TEMPORARY", "Mentor couldn't reach its AI service just now.", true));
  assert.equal(view_.retry, true);
  assert.match(view_.title, /didn't respond/);
});

test("a quota failure says 'later' and offers no retry", () => {
  const view_ = describeLearnFailure(
    apiError("UPSTREAM_QUOTA", "Mentor's AI service is temporarily unavailable. Please try again later.", false));
  assert.equal(view_.retry, false, "a retry button would invite a retry storm");
  assert.match(view_.message, /later/);
});

test("a configuration failure offers no retry", () => {
  const view_ = describeLearnFailure(
    apiError("CONFIGURATION", "Mentor isn't configured correctly.", false, 500));
  assert.equal(view_.retry, false);
});

test("an incomplete lesson and a browser timeout both offer a retry", () => {
  assert.equal(describeLearnFailure(
    apiError("UPSTREAM_INVALID_OUTPUT", "incomplete", true, 502)).retry, true);
  assert.equal(describeLearnFailure(
    new MentorApiError("too long", null, undefined, "TIMED_OUT", true)).retry, true);
});

test("an unknown error still produces a readable message", () => {
  const view_ = describeLearnFailure(new Error("TypeError at App.tsx:122"));
  assert.ok(!view_.message.includes("App.tsx"), "internals reached the screen");
  assert.equal(view_.retry, true);
});

test("a failure with a retry renders a button; one without does not", () => {
  const withRetry = view.renderStartError("t", "m", true);
  const without = view.renderStartError("Mentor is temporarily unavailable", "later", false);

  assert.match(withRetry, /Try that request again/);
  assert.ok(!/Try that request again/.test(without));
  assert.match(without, /role="alert"/);
});

// ------------------------------------------------------------ loading

test("the loading screen claims no stage is finished", () => {
  // The backend reports nothing until the whole lesson is ready, so no
  // step may be shown as done.
  const markup = view.renderLoading();

  assert.ok(!/data-state="done"/.test(markup), "a stage was marked done");
  assert.ok(!/data-state="active"/.test(markup), "a stage was marked in progress");
  assert.ok(!/%/.test(markup), "a percentage was invented");
  assert.match(markup, /What Mentor is doing/);
});

test("the loading screen always offers a way out", () => {
  const markup = view.renderLoading();
  assert.match(markup, /<button[^>]*type="button"[^>]*>Cancel/);
});

test("the loading screen announces its status", () => {
  assert.match(view.renderLoading(), /role="status"/);
});

test("a slow wait is described honestly, and only once it is slow", () => {
  assert.equal(isSlow(SLOW_AFTER_SECONDS - 1), false);
  assert.equal(isSlow(SLOW_AFTER_SECONDS), true);
  assert.match(loadingNote(5), /under a minute/);
  assert.match(loadingNote(SLOW_AFTER_SECONDS + 5), /longer than usual/);
});

test("Home is available while a lesson is being prepared", () => {
  // Safe now that a result arriving after Home is dropped by the gate.
  assert.equal(showsHome("loading"), true);
  assert.equal(showsHome("session"), true);
  assert.equal(showsHome("input"), false);
});

/**
 * What every request to Mentor's API carries, and what it must not.
 *
 * The real client, with two things swapped: where the token comes from,
 * and `fetch`. Everything between them — the header assembly, the error
 * mapping, the request body — is the code that runs in a browser.
 *
 * The property under test is the identity change this phase is about.
 * A request used to name the learner whose progress it touched, in its
 * own body, chosen by the caller. It now names nobody: the only thing
 * identifying anyone is a signature the backend verifies.
 */

import assert from "node:assert/strict";
import test from "node:test";

import {
  MentorApiError,
  SIGNED_OUT,
  authorized,
  fetchVideoJob,
  startLearning,
  submitAssessment,
  useTokenSource,
} from "../api/mentorApi.ts";
import { makeConcept, makeExplanation } from "./fixtures.ts";

interface Recorded {
  url: string;
  init: RequestInit | undefined;
}

/** Run `body` with fetch stubbed, and hand back what it was asked for. */
async function capture(
  response: { status?: number; body?: unknown },
  body: () => Promise<unknown>,
): Promise<Recorded[]> {
  const calls: Recorded[] = [];
  const host = globalThis as { fetch?: unknown };
  const previous = host.fetch;

  host.fetch = async (url: string, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    const status = response.status ?? 200;
    return {
      ok: status >= 200 && status < 300,
      status,
      headers: new Map<string, string>() as unknown as Headers,
      json: async () => response.body ?? {},
      text: async () => JSON.stringify(response.body ?? {}),
    } as unknown as Response;
  };

  try {
    await body().catch(() => undefined);
  } finally {
    host.fetch = previous;
  }
  return calls;
}

function headersOf(call: Recorded): Record<string, string> {
  return (call.init?.headers ?? {}) as Record<string, string>;
}

function bodyOf(call: Recorded): Record<string, unknown> {
  return JSON.parse(String(call.init?.body ?? "{}"));
}

// A Headers stand-in whose .get() returns nothing, which is what the
// real one does for a header the server did not send.
type Headers = { get(name: string): string | null };

// ------------------------------------------------------------- the header

test("a signed-in request carries the bearer token", async () => {
  const restore = useTokenSource(async () => "a-real-access-token");
  try {
    const [call] = await capture({ body: {} }, () => startLearning("teach me"));
    assert.equal(headersOf(call).Authorization, "Bearer a-real-access-token");
  } finally {
    useTokenSource(restore);
  }
});

test("a signed-out request simply goes without one", async () => {
  // Not an error thrown in the browser: the backend answers 401, and
  // that is the same answer an expired or forged token gets. One path,
  // one behaviour.
  const restore = useTokenSource(async () => null);
  try {
    const [call] = await capture({ body: {} }, () => startLearning("teach me"));
    assert.equal(headersOf(call).Authorization, undefined);
    assert.equal(headersOf(call)["Content-Type"], "application/json");
  } finally {
    useTokenSource(restore);
  }
});

test("polling a video job is authenticated too", async () => {
  const restore = useTokenSource(async () => "a-real-access-token");
  try {
    const [call] = await capture({ body: { job_id: "j", status: "queued" } }, () =>
      fetchVideoJob("a-job-id"),
    );
    assert.equal(headersOf(call).Authorization, "Bearer a-real-access-token");
    assert.match(call.url, /\/video-jobs\/a-job-id$/);
  } finally {
    useTokenSource(restore);
  }
});

test("the token is fetched per request, never cached in this module", async () => {
  // getSession() refreshes an expired token before returning it, so a
  // cached one is a tab left open overnight failing for no visible
  // reason.
  let issued = 0;
  const restore = useTokenSource(async () => `token-${++issued}`);
  try {
    const first = await authorized();
    const second = await authorized();
    assert.equal(first.Authorization, "Bearer token-1");
    assert.equal(second.Authorization, "Bearer token-2");
  } finally {
    useTokenSource(restore);
  }
});

test("nothing but Authorization is added to a request", async () => {
  const restore = useTokenSource(async () => "a-real-access-token");
  try {
    const headers = await authorized({ "Content-Type": "application/json" });
    assert.deepEqual(Object.keys(headers).sort(), [
      "Authorization",
      "Content-Type",
    ]);
  } finally {
    useTokenSource(restore);
  }
});

// ------------------------------------------------------------- the body

test("a learning request names a prompt and nobody at all", async () => {
  const restore = useTokenSource(async () => "a-real-access-token");
  try {
    const [call] = await capture({ body: {} }, () =>
      startLearning("I don't understand recursion"),
    );
    const sent = bodyOf(call);

    assert.deepEqual(Object.keys(sent), ["prompt"]);
    assert.equal(sent.prompt, "I don't understand recursion");
    assert.ok(!("learner_id" in sent));
    assert.ok(!("user_id" in sent));
  } finally {
    useTokenSource(restore);
  }
});

test("a submission names the assessment, not the learner", async () => {
  const restore = useTokenSource(async () => "a-real-access-token");
  try {
    const [call] = await capture({ body: {} }, () =>
      submitAssessment({
        concept: makeConcept(),
        plan: { steps: ["a"], explanation_style: "visual", estimated_steps: 1 },
        visual_explanation: makeExplanation(),
        submission: {
          assessment_id: "as_7f3c91",
          answers: [{ number: 1, selected_option_id: "A" }],
        },
      }),
    );
    const sent = bodyOf(call);

    assert.deepEqual(
      Object.keys(sent).sort(),
      ["concept", "plan", "submission", "visual_explanation"],
    );
    assert.ok(!("learner_id" in sent));
    // The answer key never came to the browser, so the handle is what
    // goes back — and the backend looks it up against the token.
    const submission = sent.submission as Record<string, unknown>;
    assert.equal(submission.assessment_id, "as_7f3c91");
  } finally {
    useTokenSource(restore);
  }
});

test("no request body ever carries a token", async () => {
  // A credential belongs in a header, never in something that might be
  // logged, echoed back or stored as a payload.
  const restore = useTokenSource(async () => "a-real-access-token");
  try {
    const [call] = await capture({ body: {} }, () => startLearning("x"));
    assert.ok(!String(call.init?.body ?? "").includes("a-real-access-token"));
  } finally {
    useTokenSource(restore);
  }
});

// -------------------------------------------------------------- failures

test("a 401 is reported as a session that ended, not as a retry", async () => {
  const restore = useTokenSource(async () => "an-expired-token");
  try {
    let caught: unknown;
    await capture({ status: 401 }, async () => {
      try {
        await startLearning("x");
      } catch (error) {
        caught = error;
      }
    });

    assert.ok(caught instanceof MentorApiError);
    if (!(caught instanceof MentorApiError)) return;
    assert.equal(caught.status, 401);
    assert.equal(caught.unauthenticated, true);
    assert.equal(caught.message, SIGNED_OUT);
    assert.match(caught.message, /Sign in again/);
  } finally {
    useTokenSource(restore);
  }
});

test("a 500 keeps its own message and stays retryable", async () => {
  const restore = useTokenSource(async () => "a-real-access-token");
  try {
    let caught: unknown;
    await capture({ status: 500 }, async () => {
      try {
        await startLearning("x");
      } catch (error) {
        caught = error;
      }
    });

    assert.ok(caught instanceof MentorApiError);
    if (!(caught instanceof MentorApiError)) return;
    assert.equal(caught.unauthenticated, false);
    assert.notEqual(caught.message, SIGNED_OUT);
  } finally {
    useTokenSource(restore);
  }
});

test("a 401 while polling stops the wait rather than retrying it", async () => {
  // Polling harder with a dead session gets the same answer forever.
  const restore = useTokenSource(async () => "an-expired-token");
  try {
    const host = globalThis as { fetch?: unknown };
    const previous = host.fetch;
    host.fetch = async () =>
      ({ ok: false, status: 401, headers: new Map() } as unknown as Response);
    try {
      assert.deepEqual(await fetchVideoJob("a-job"), { kind: "unknown" });
    } finally {
      host.fetch = previous;
    }
  } finally {
    useTokenSource(restore);
  }
});

/**
 * Making sure a slow answer cannot arrive at the wrong moment.
 *
 * A lesson takes Gemini tens of seconds to write, and sometimes a
 * minute or more. In that time a learner can go Home, ask something
 * else, or give up. Without this, whichever request finished LAST would
 * decide what is on screen — so a request abandoned a minute ago could
 * resurrect an old lesson over the question box, and a late failure
 * could overwrite a newer success.
 *
 * The rule here is simple: only the most recent request is allowed to
 * change anything. Every request takes a ticket when it starts; starting
 * another one, or cancelling, invalidates every earlier ticket; and a
 * result whose ticket is no longer current is dropped unread.
 *
 * Deliberately plain: a counter, an AbortController and a timer. No
 * state library, no cache, no retry. Retrying is the learner's decision.
 */

import { TIMED_OUT_REASON } from "../api/mentorApi.ts";

export interface Ticket {
  readonly id: number;
  readonly signal: AbortSignal;
}

export class RequestGate {
  private current = 0;
  private controller: AbortController | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;

  /** True while a request holding the current ticket is still running. */
  get pending(): boolean {
    return this.controller !== null;
  }

  /**
   * Start a request, superseding any earlier one.
   *
   * The earlier request's fetch is aborted, which frees the browser's
   * connection. It does not stop the server: a lesson the server was
   * already writing is finished there and simply never shown.
   */
  begin(timeoutMs?: number): Ticket {
    this.cancel();
    const controller = new AbortController();
    this.controller = controller;
    this.current += 1;

    if (timeoutMs !== undefined) {
      this.timer = setTimeout(() => {
        controller.abort(TIMED_OUT_REASON);
      }, timeoutMs);
    }
    return { id: this.current, signal: controller.signal };
  }

  /** Whether this ticket still belongs to the request that may act. */
  isCurrent(ticket: Ticket): boolean {
    return ticket.id === this.current;
  }

  /** The request finished; free the gate if it was still the current one. */
  finish(ticket: Ticket): void {
    if (!this.isCurrent(ticket)) return;
    this.clearTimer();
    this.controller = null;
  }

  /** Abandon whatever is running. Its result, when it comes, is ignored. */
  cancel(): void {
    this.clearTimer();
    if (this.controller) {
      this.controller.abort();
      this.controller = null;
    }
    this.current += 1;
  }

  private clearTimer(): void {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
  }
}

export type Guarded<T> =
  | { status: "ok"; value: T }
  | { status: "failed"; error: unknown }
  | { status: "stale" };

/**
 * Run `work` through the gate and say whether its result may be used.
 *
 * "stale" means the learner has moved on — went Home, or started
 * another request — and the caller must do nothing at all: not show the
 * result, not show the error, not change the phase. That is the whole of
 * the protection, and it is why callers switch on this rather than on
 * the promise.
 */
export async function guarded<T>(
  gate: RequestGate,
  work: (signal: AbortSignal) => Promise<T>,
  timeoutMs?: number,
): Promise<Guarded<T>> {
  const ticket = gate.begin(timeoutMs);
  try {
    const value = await work(ticket.signal);
    if (!gate.isCurrent(ticket)) return { status: "stale" };
    return { status: "ok", value };
  } catch (error) {
    if (!gate.isCurrent(ticket)) return { status: "stale" };
    return { status: "failed", error };
  } finally {
    gate.finish(ticket);
  }
}

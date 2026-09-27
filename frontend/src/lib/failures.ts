/**
 * What to tell a learner when a lesson could not be prepared.
 *
 * The backend names the kind of failure; this decides what the screen
 * says about it and — just as important — whether it offers to try
 * again. A retry button is a claim that pressing it might work. For a
 * timeout it might; for an exhausted quota it will not, and inviting
 * the learner to press it repeatedly is how a quota stays exhausted; for
 * a missing key nothing the learner does can help.
 *
 * Every message shown is either the backend's own fixed sentence or one
 * of the strings below. Nothing from an exception, a stack or a provider
 * payload ever reaches the screen.
 */

import { MentorApiError } from "../api/mentorApi.ts";

export interface FailureView {
  title: string;
  message: string;
  /** Whether a "try again" action makes sense. */
  retry: boolean;
}

const GENERIC =
  "Something went wrong while preparing this lesson. Please try again.";

export function describeLearnFailure(error: unknown): FailureView {
  if (!(error instanceof MentorApiError)) {
    return { title: "Mentor couldn't start", message: GENERIC, retry: true };
  }

  switch (error.code) {
    case "UPSTREAM_TEMPORARY":
      return {
        title: "Mentor's AI service didn't respond in time",
        message: error.message,
        retry: true,
      };
    case "TIMED_OUT":
      return {
        title: "This is taking too long",
        message: error.message,
        retry: true,
      };
    case "UPSTREAM_INVALID_OUTPUT":
      return {
        title: "The lesson came back incomplete",
        message: error.message,
        retry: true,
      };
    case "UPSTREAM_QUOTA":
      // No retry: the honest message is "later", and a button saying
      // "try again" would contradict it.
      return {
        title: "Mentor is temporarily unavailable",
        message: error.message,
        retry: false,
      };
    case "CONFIGURATION":
      return {
        title: "Mentor isn't set up correctly",
        message: error.message,
        retry: false,
      };
    case "INTERNAL":
      return { title: "Mentor couldn't start", message: error.message, retry: true };
    default:
      break;
  }

  if (error.unauthenticated) {
    return { title: "You've been signed out", message: error.message, retry: false };
  }
  if (error.unreachable) {
    return {
      title: "Mentor couldn't connect",
      message: error.message,
      retry: true,
    };
  }
  return {
    title: "Mentor couldn't start",
    message: error.message || GENERIC,
    retry: error.retryable ?? true,
  };
}

/** Whether an error only means the learner cancelled on purpose. */
export function isCancellation(error: unknown): boolean {
  return error instanceof MentorApiError && error.code === "CANCELLED";
}

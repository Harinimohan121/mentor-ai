"""What kind of trouble the language model is in.

Mentor depends on one external service it does not control, and that
service fails in ways that call for different responses. A 504 after
sixty seconds and a 429 at the end of the daily quota are both "Gemini
did not answer", but telling a learner to try again means something in
the first case and nothing at all in the second — and a malformed
lesson is a different problem again: the call worked, what came back
did not.

So every failure at the Gemini boundary is sorted into one of four kinds
here, once, and everything above reads the kind rather than the
provider's exception. That keeps the SDK's types out of the API, and it
means the frontend's contract is Mentor's, not Google's.

  temporary       timeouts, 5xx, dropped connections. Worth retrying, by
                  the learner, deliberately.
  quota           429 / RESOURCE_EXHAUSTED. Not worth retrying soon, and
                  retrying repeatedly is how a quota stays exhausted.
  configuration   no key, a rejected key, a model that does not exist, a
                  request the provider calls malformed. Retrying cannot
                  fix any of these.
  invalid_output  the call succeeded and the content broke a contract —
                  no structured output, or a lesson that failed its own
                  validation. A new generation may well be fine.

What is deliberately NOT here: a retry. The SDK client already retries
429 and 503 with backoff, and that stays the one retry boundary. This
module only names what happened after those attempts ran out.
"""

from __future__ import annotations

from typing import Literal

FailureKind = Literal["temporary", "quota", "configuration", "invalid_output"]


class LLMFailure(Exception):
    """The language model could not produce what was asked for.

    `kind` is what callers branch on. `status` is the provider's HTTP
    status where there was one, kept for the server log and never sent to
    a client. The message is Mentor's own sentence, not the provider's —
    the provider's text stays on the chained exception, where the log can
    see it and no response can.
    """

    def __init__(
        self,
        kind: FailureKind,
        message: str,
        status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.kind: FailureKind = kind
        self.status = status


# Statuses a 5xx-shaped failure can carry that mean "the service is
# struggling right now" rather than "your request is wrong".
_TEMPORARY_STATUSES = {408, 500, 502, 503, 504}


def classify(exc: BaseException) -> LLMFailure | None:
    """Name what kind of failure `exc` is, or None if it is not the model's.

    None is an answer, not a gap: an exception this function does not
    recognise is a bug in Mentor, and turning it into "the AI service is
    busy" would hide it behind a message that sends the learner off to
    retry something that will fail the same way.
    """
    if isinstance(exc, LLMFailure):
        return exc

    status = _provider_status(exc)
    if status is not None:
        text = (getattr(exc, "status", "") or "").upper()
        if status == 429 or text == "RESOURCE_EXHAUSTED":
            return LLMFailure("quota", "the model's rate limit or quota is exhausted", status)
        if status in _TEMPORARY_STATUSES or status >= 500:
            return LLMFailure("temporary", "the model did not answer in time", status)
        # Every other 4xx: the key, the model name or the request itself
        # was refused. The same request will be refused again.
        return LLMFailure("configuration", "the model rejected the request", status)

    if _is_transport_failure(exc):
        return LLMFailure("temporary", "the model could not be reached")

    return None


def _provider_status(exc: BaseException) -> int | None:
    """The HTTP status of a google-genai API error, if this is one."""
    try:
        from google.genai import errors
    except ImportError:  # pragma: no cover - the dependency is declared
        return None
    if isinstance(exc, errors.APIError):
        code = getattr(exc, "code", None)
        return int(code) if isinstance(code, int) else None
    return None


def _is_transport_failure(exc: BaseException) -> bool:
    """A timeout or a connection that never completed.

    The client's own sixty-second timeout surfaces as an httpx timeout,
    which is a TransportError; the standard library's equivalents are
    included for anything that bypasses httpx.
    """
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    try:
        import httpx
    except ImportError:  # pragma: no cover
        return False
    return isinstance(exc, httpx.TransportError)

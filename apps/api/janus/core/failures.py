"""What a failure tells its readers: a stable code plus a plain message.

Scan events and the rows behind a share link (scan error, cluster and verification reasons,
report notes) are public to anyone with the link. So none of them ever carries exception text,
class names, provider error bodies, tracebacks or file paths. Each failure site maps its
exception to a `ScanFailure` here and logs the exception itself server-side only.

- `scan.failed` and the scan row's `error`: `describe_failure`
- tool and page-load failures (`tool.failed`, `page.not_audited`, verification reasons,
  `audit.final` errors): `describe_tool_error`
- LLM-layer failures (`agent.failed`, `ai.unavailable`, `llm.unavailable`, report notes):
  `describe_llm_error`
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import httpx
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from janus.core.ssrf import UrlRejectedError
from janus.llm.errors import (
    BudgetExceededError,
    CassetteMissError,
    LLMUnavailableError,
    OutputValidationError,
    QuotaExhaustedError,
)


@dataclass(frozen=True)
class ScanFailure:
    code: str
    message: str

    def payload(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


# ---- whole-scan failures (scan.failed, scans.error) --------------------------------------

STOPPED = ScanFailure(
    "stopped", "The scan was stopped before it finished (time limit reached or server restart)."
)
INTERNAL = ScanFailure("internal", "The scan failed unexpectedly.")
WORKER_RESTARTED = ScanFailure(
    "worker_restarted", "The worker restarted during this scan, so it did not finish."
)
WORKER_UNRESPONSIVE = ScanFailure(
    "worker_unresponsive", "The worker stopped responding during this scan, so it did not finish."
)
PERSIST_FAILED_MESSAGE = "Some progress could not be saved; it will be retried at the next step."


def describe_failure(exc: BaseException) -> ScanFailure:
    if isinstance(exc, asyncio.CancelledError):
        return STOPPED
    if isinstance(exc, UrlRejectedError):
        # RejectCode values and their messages are written for users (core/ssrf.py).
        return ScanFailure("url_rejected", f"The URL cannot be scanned: {exc.message}"[:500])
    return INTERNAL


# ---- tool and page-load failures ----------------------------------------------------------

PAGE_TIMEOUT = ScanFailure("page_timeout", "The page took too long to respond.")
BROWSER_ERROR = ScanFailure("browser_error", "The browser could not load or inspect the page.")
NETWORK_ERROR = ScanFailure("network_error", "The page could not be fetched.")
TOOL_INTERNAL = ScanFailure("internal", "The check failed unexpectedly.")
CHECK_TIMEOUT = ScanFailure(
    "check_timeout", "This check took too long on this page (very large pages can do this)."
)
TIME_BUDGET = ScanFailure("time_budget", "The scan time budget ran out before this page.")


def describe_tool_error(exc: BaseException) -> ScanFailure:
    if isinstance(exc, UrlRejectedError):
        return ScanFailure("url_rejected", f"The page's URL was refused: {exc.message}"[:500])
    if isinstance(exc, (TimeoutError, PlaywrightTimeoutError)):
        return PAGE_TIMEOUT
    if isinstance(exc, PlaywrightError):
        return BROWSER_ERROR
    if isinstance(exc, httpx.HTTPError):
        return NETWORK_ERROR
    return TOOL_INTERNAL


# ---- LLM-layer failures -------------------------------------------------------------------

NO_LLM = ScanFailure("no_llm", "AI analysis is not available for this scan.")
AI_DISABLED = ScanFailure("ai_disabled", "AI analysis was turned off for this scan.")
QUOTA_EXHAUSTED = ScanFailure(
    "quota_exhausted", "Every AI model for this step is out of its daily quota."
)
LLM_UNAVAILABLE = ScanFailure("llm_unavailable", "The AI providers could not be reached.")
INVALID_OUTPUT = ScanFailure("invalid_output", "The AI's answer did not match the expected format.")
CASSETTE_MISS = ScanFailure("cassette_miss", "No recorded AI response matched this request.")
LLM_INTERNAL = ScanFailure("internal", "The AI step failed unexpectedly.")
HONESTY_FAILED = ScanFailure(
    "honesty_failed", "The AI-written report used banned wording, so it was withheld."
)
DAILY_QUOTA = "daily_quota"


def describe_llm_error(exc: BaseException) -> ScanFailure:
    if isinstance(exc, QuotaExhaustedError):  # before its base class LLMUnavailableError
        return QUOTA_EXHAUSTED
    if isinstance(exc, LLMUnavailableError):
        return LLM_UNAVAILABLE
    if isinstance(exc, OutputValidationError):
        return INVALID_OUTPUT
    if isinstance(exc, BudgetExceededError):
        # app-written: the kind and numbers, never provider text
        return ScanFailure(
            "budget_exceeded", f"The scan's {exc.kind} budget is used up ({exc.used:g} of "
            f"{exc.limit:g})."
        )  # fmt: skip
    if isinstance(exc, CassetteMissError):
        return CASSETTE_MISS
    return LLM_INTERNAL

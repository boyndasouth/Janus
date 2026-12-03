"""What a failed scan tells its readers: a stable code plus a plain message.

The same pair goes into the `scan.failed` event payload (`{code, message}`) and the scan row's
`error` (the message). Anyone with the share link can read both, so neither ever carries
exception text, class names, tracebacks or file paths: those are logged server-side only.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from janus.core.ssrf import UrlRejectedError


@dataclass(frozen=True)
class ScanFailure:
    code: str
    message: str

    def payload(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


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

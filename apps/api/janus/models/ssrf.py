"""Models for SSRF-validated URLs and fetches."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

RejectCode = Literal[
    "invalid_url",
    "scheme_not_allowed",
    "credentials_not_allowed",
    "port_not_allowed",
    "dns_failed",
    "blocked_ip",
    "too_many_redirects",
    "response_too_large",
]


class ValidatedUrl(BaseModel):
    model_config = ConfigDict(frozen=True)

    url: str
    """Normalized URL (lowercased host, no fragment, no default port)."""
    scheme: Literal["http", "https"]
    host: str
    port: int
    resolved_ips: list[str]
    dev_allowed: bool = False
    """True only when the host matched SSRF_DEV_ALLOW_HOSTS (dev/test)."""


class SafeResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    final: ValidatedUrl
    hops: list[ValidatedUrl]
    """Every URL visited, start first; each one was validated before it was requested."""
    status_code: int
    content_type: str
    body: bytes

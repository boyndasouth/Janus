"""Request/response schemas of the HTTP API (SPEC §8). The frontend's TypeScript types are
generated from the OpenAPI schema these produce (apps/api/openapi.json)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    code: str = Field(examples=["rate_limited"])
    message: str


class ErrorBody(BaseModel):
    """Every error response: `{error: {code, message}}`."""

    error: ErrorDetail


ComponentStatus = Literal["ok", "down", "not_configured"]


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    db: ComponentStatus
    redis: ComponentStatus

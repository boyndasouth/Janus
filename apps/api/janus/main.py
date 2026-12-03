"""FastAPI app (SPEC §8). `create_app` builds it; the lifespan opens the DB pool, Redis and an
HTTP client (or uses injected `Resources` in tests). A dependency that is down at startup does
not stop the API: routes that need it answer 503, and /healthz shows it."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from arq.connections import create_pool as create_redis_pool
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from janus.core.auth import JwtVerifier
from janus.core.config import Settings, assert_production_ready, get_settings
from janus.core.db import create_pool
from janus.core.errors import install_error_handlers
from janus.core.queue import redis_settings
from janus.core.storage import SupabaseStorage
from janus.routes import events, health, me, public, scans
from janus.routes.deps import Resources

log = logging.getLogger(__name__)


async def open_resources(settings: Settings) -> Resources:
    http = httpx.AsyncClient()
    resources = Resources(settings=settings, http=http, verifier=JwtVerifier(settings, http))
    if settings.database_url:
        try:
            resources.pool = await create_pool(settings)
        except Exception as exc:  # noqa: BLE001 - network/auth/protocol errors: keep serving
            log.error("database unavailable at startup: %s", type(exc).__name__)
    if settings.redis_url:
        try:
            resources.redis = await create_redis_pool(redis_settings(settings))
        except Exception as exc:  # noqa: BLE001 - redis connection errors: keep serving
            log.error("redis unavailable at startup: %s", type(exc).__name__)
    if settings.supabase_url and settings.supabase_service_role_key:
        resources.storage = SupabaseStorage(http, settings)
    return resources


async def close_resources(resources: Resources) -> None:
    if resources.pool is not None:
        await resources.pool.close()
    if resources.redis is not None:
        await resources.redis.aclose()
    await resources.http.aclose()


def _use_error_body_for_validation(app: FastAPI) -> None:
    """FastAPI documents 422 as its own HTTPValidationError, but our handler answers with the
    error shape: make the schema say what the API actually sends."""
    generate = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema
        schema = generate()
        for methods in schema.get("paths", {}).values():
            for op in methods.values():
                response = op.get("responses", {}).get("422")
                if response is not None:
                    response["description"] = "validation_error"
                    response["content"] = {
                        "application/json": {"schema": {"$ref": "#/components/schemas/ErrorBody"}}
                    }
        components = schema.get("components", {}).get("schemas", {})
        components.pop("HTTPValidationError", None)
        components.pop("ValidationError", None)
        app.openapi_schema = schema
        return schema

    app.openapi = openapi  # type: ignore[method-assign]


def create_app(settings: Settings | None = None, *, resources: Resources | None = None) -> FastAPI:
    settings = settings or (resources.settings if resources else get_settings())
    assert_production_ready(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        owned = resources is None
        app.state.resources = resources or await open_resources(settings)
        try:
            yield
        finally:
            if owned:
                await close_resources(app.state.resources)

    app = FastAPI(
        title="Janus API",
        version="0.4.0",
        description=(
            "Audit a site's accessibility, write source-level fixes, and verify each fix in a "
            "real browser. Automated testing cannot confirm conformance; reports list what "
            "still needs a human."
        ),
        lifespan=lifespan,
    )
    if resources is not None:
        app.state.resources = resources  # available without running the lifespan
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type", "X-Share-Slug", "Last-Event-ID"],
        expose_headers=["Retry-After"],
    )
    install_error_handlers(app)
    _use_error_body_for_validation(app)
    app.include_router(health.router)
    app.include_router(scans.router)
    app.include_router(events.router)
    app.include_router(public.router)
    app.include_router(me.router)
    return app


app = create_app()

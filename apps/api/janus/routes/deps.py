"""Shared API resources (created in the app lifespan, or injected by tests) and the request
dependencies routes use: settings, the DB pool, Redis, and the signed-in user."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any

import httpx
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from janus.core.auth import AuthUnavailableError, AuthUser, InvalidTokenError, JwtVerifier
from janus.core.config import Settings
from janus.core.errors import ApiError, unavailable
from janus.core.ssrf import Resolver, system_resolver
from janus.core.storage import SupabaseStorage


@dataclass
class Resources:
    settings: Settings
    http: httpx.AsyncClient
    verifier: JwtVerifier
    pool: Any = None
    """asyncpg pool, or None when DATABASE_URL is unset / unreachable."""
    redis: Any = None
    """arq's ArqRedis (enqueue + rate limits), or None when REDIS_URL is unset / unreachable."""
    storage: SupabaseStorage | None = None
    resolver: Resolver = system_resolver


def get_resources(request: Request) -> Resources:
    return request.app.state.resources


ResourcesDep = Annotated[Resources, Depends(get_resources)]


def get_pool(resources: ResourcesDep) -> Any:
    if resources.pool is None:
        raise unavailable("db_unavailable", "The database is not available right now.")
    return resources.pool


PoolDep = Annotated[Any, Depends(get_pool)]

_bearer = HTTPBearer(auto_error=False, description="Supabase access token (signed-in users)")


async def optional_user(
    resources: ResourcesDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> AuthUser | None:
    """No Authorization header: anonymous. A header with a bad token is an error (never a
    silent downgrade to anonymous)."""
    if credentials is None:
        return None
    try:
        return await resources.verifier.verify(credentials.credentials)
    except InvalidTokenError as exc:
        raise ApiError(
            401,
            "invalid_token",
            "The sign-in token is not valid or has expired.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except AuthUnavailableError as exc:
        raise unavailable("auth_unavailable", str(exc)) from exc


OptionalUser = Annotated[AuthUser | None, Depends(optional_user)]


async def required_user(user: OptionalUser) -> AuthUser:
    if user is None or user.is_anonymous:
        raise ApiError(
            401, "unauthorized", "Sign in to use this.", headers={"WWW-Authenticate": "Bearer"}
        )
    return user


RequiredUser = Annotated[AuthUser, Depends(required_user)]

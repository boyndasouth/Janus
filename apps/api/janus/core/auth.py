"""Supabase access-token verification (signed-in routes).

Supabase signs new sessions with asymmetric keys (ES256/RS256) published at the project's JWKS
endpoint; projects that have not migrated (and tokens issued before a migration) use the legacy
HS256 secret. Both are verified locally:

- the token's `alg` picks the path, but only from a fixed allow-list (never `none`), and the key
  itself must match: a JWKS key by `kid`, or the HS256 secret;
- the JWKS is cached for `JWKS_CACHE_S` and refetched once when an unknown `kid` appears (key
  rotation), at most every 30 s;
- `exp`, `aud` (`authenticated`), `iss` (`<SUPABASE_URL>/auth/v1`) and `sub` are required.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass
from typing import Any, cast

import httpx
import jwt

from janus.core.config import Settings

ASYMMETRIC_ALGS = frozenset({"ES256", "RS256"})
LEEWAY_S = 30
_MIN_REFETCH_S = 30.0


class InvalidTokenError(Exception):
    """The bearer token is not a valid Supabase access token for this project."""


class AuthUnavailableError(Exception):
    """The token could not be checked (JWKS unreachable, or auth is not configured)."""


@dataclass(frozen=True)
class AuthUser:
    id: str
    is_anonymous: bool = False
    """Supabase anonymous sign-ins get anonymous limits."""


class JwtVerifier:
    def __init__(self, settings: Settings, client: httpx.AsyncClient) -> None:
        self._settings = settings
        self._client = client
        self._keys: dict[str, Any] = {}
        self._fetched_at = 0.0
        self._lock = asyncio.Lock()

    @property
    def configured(self) -> bool:
        return bool(self._settings.supabase_url)

    async def verify(self, token: str) -> AuthUser:
        if not self.configured:
            raise AuthUnavailableError("Sign-in is not configured on this server.")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise InvalidTokenError("malformed token") from exc
        alg = header.get("alg")
        if alg in ASYMMETRIC_ALGS:
            kid = header.get("kid")
            if not isinstance(kid, str):
                raise InvalidTokenError("token has no key id")
            key = await self._jwks_key(kid)
        elif alg == "HS256":
            if not self._settings.supabase_jwt_secret:
                raise InvalidTokenError("HS256 tokens are not accepted (no legacy secret)")
            key = self._settings.supabase_jwt_secret
        else:
            raise InvalidTokenError(f"algorithm {alg!r} is not allowed")
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key=key,
                algorithms=[cast(str, alg)],
                audience=self._settings.supabase_jwt_audience,
                issuer=self._settings.supabase_issuer,
                leeway=LEEWAY_S,
                options={"require": ["exp", "sub", "aud", "iss"]},
            )
        except jwt.PyJWTError as exc:
            raise InvalidTokenError(str(exc)) from exc
        sub = claims.get("sub")
        try:
            user_id = str(uuid.UUID(str(sub)))
        except ValueError as exc:
            raise InvalidTokenError("subject is not a user id") from exc
        if claims.get("role") not in (None, "authenticated"):
            raise InvalidTokenError("token is not a signed-in user's token")
        return AuthUser(id=user_id, is_anonymous=claims.get("is_anonymous") is True)

    async def _jwks_key(self, kid: str) -> Any:
        now = time.monotonic()
        if kid not in self._keys or now - self._fetched_at > self._settings.jwks_cache_s:
            async with self._lock:
                stale = time.monotonic() - self._fetched_at
                expired = stale > self._settings.jwks_cache_s
                if expired or (kid not in self._keys and stale > _MIN_REFETCH_S):
                    await self._refresh()
        key = self._keys.get(kid)
        if key is None:
            raise InvalidTokenError("unknown signing key")
        return key

    async def _refresh(self) -> None:
        try:
            response = await self._client.get(
                self._settings.supabase_jwks_url, timeout=self._settings.supabase_http_timeout_s
            )
            response.raise_for_status()
            jwks = jwt.PyJWKSet.from_dict(response.json())
        except (httpx.HTTPError, ValueError, jwt.PyJWTError) as exc:
            if self._keys:  # keep serving the cached keys through a JWKS blip; retry in 30 s
                self._fetched_at = time.monotonic() - self._settings.jwks_cache_s + _MIN_REFETCH_S
                return
            raise AuthUnavailableError("Could not load the sign-in keys.") from exc
        self._keys = {k.key_id: k.key for k in jwks.keys if k.key_id}
        self._fetched_at = time.monotonic()

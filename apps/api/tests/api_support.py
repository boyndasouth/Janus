"""Helpers for API tests: an app with injected resources, tokens signed with test keys, and a
JWKS served through httpx.MockTransport (no network)."""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi import FastAPI
from jwt.algorithms import get_default_algorithms

from janus.core.auth import JwtVerifier
from janus.core.config import Settings
from janus.main import create_app
from janus.routes.deps import Resources

SUPABASE_URL = "https://ref.supabase.co"
HS_SECRET = "legacy-hs256-secret-for-tests-only-0123456789"  # noqa: S105
USER_A = "00000000-0000-0000-0000-00000000000a"
USER_B = "00000000-0000-0000-0000-00000000000b"


class Keys:
    """An ES256 and an RS256 key pair plus the JWKS that publishes their public halves."""

    def __init__(self) -> None:
        self.ec = ec.generate_private_key(ec.SECP256R1())
        self.rsa = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.jwks_requests = 0
        self.jwks_up = True
        self.published = {"ec-1", "rsa-1"}

    def jwks(self) -> dict[str, Any]:
        keys: list[dict[str, Any]] = []
        for kid, key, alg in (("ec-1", self.ec, "ES256"), ("rsa-1", self.rsa, "RS256")):
            if kid in self.published:
                public = key.public_key()
                jwk = dict(get_default_algorithms()[alg].to_jwk(public, as_dict=True))
                keys.append(jwk | {"kid": kid, "alg": alg, "use": "sig"})
        return {"keys": keys}

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/.well-known/jwks.json"):
            self.jwks_requests += 1
            if not self.jwks_up:
                return httpx.Response(503)
            return httpx.Response(200, json=self.jwks())
        return httpx.Response(404)


def claims(sub: str = USER_A, **over: Any) -> dict[str, Any]:
    now = int(time.time())
    base: dict[str, Any] = {
        "sub": sub,
        "aud": "authenticated",
        "iss": f"{SUPABASE_URL}/auth/v1",
        "role": "authenticated",
        "iat": now,
        "exp": now + 3600,
        "session_id": str(uuid.uuid4()),
    }
    return base | over


def es256_token(keys: Keys, kid: str = "ec-1", **over: Any) -> str:
    return jwt.encode(claims(**over), keys.ec, algorithm="ES256", headers={"kid": kid})


def rs256_token(keys: Keys, **over: Any) -> str:
    return jwt.encode(claims(**over), keys.rsa, algorithm="RS256", headers={"kid": "rsa-1"})


def hs256_token(secret: str = HS_SECRET, **over: Any) -> str:
    return jwt.encode(claims(**over), secret, algorithm="HS256")


def api_settings(**over: Any) -> Settings:
    values: dict[str, Any] = {
        "supabase_url": SUPABASE_URL,
        "supabase_jwt_secret": HS_SECRET,
        "ip_hash_salt": "test-salt",
        "ssrf_dev_allow_hosts": ["127.0.0.1"],
    }
    return Settings(_env_file=None, **(values | over))  # pyright: ignore[reportCallIssue]


def make_resources(
    settings: Settings | None = None, *, keys: Keys | None = None, **over: Any
) -> Resources:
    settings = settings or api_settings()
    keys = keys or Keys()
    http = httpx.AsyncClient(transport=httpx.MockTransport(keys.handler))
    resources = Resources(settings=settings, http=http, verifier=JwtVerifier(settings, http))
    for name, value in over.items():
        setattr(resources, name, value)
    return resources


@asynccontextmanager
async def client_for(app: FastAPI) -> AsyncGenerator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def app_with(resources: Resources) -> FastAPI:
    return create_app(resources=resources)

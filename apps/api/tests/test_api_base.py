"""API skeleton: error shape, health, and Supabase JWT verification (no DB, no network)."""

from __future__ import annotations

from typing import Any

import pytest

from janus.core import auth as auth_module
from janus.core.auth import AuthUnavailableError, InvalidTokenError, JwtVerifier
from janus.routes.deps import OptionalUser, RequiredUser
from tests.api_support import (
    USER_A,
    Keys,
    api_settings,
    app_with,
    claims,
    client_for,
    es256_token,
    hs256_token,
    make_resources,
    rs256_token,
)


def _error(body: Any) -> tuple[str, str]:
    assert set(body) == {"error"} and set(body["error"]) == {"code", "message"}
    return body["error"]["code"], body["error"]["message"]


# ---- error shape ---------------------------------------------------------------------------


async def test_unknown_route_uses_error_shape() -> None:
    async with client_for(app_with(make_resources())) as client:
        response = await client.get("/api/nope")
    assert response.status_code == 404
    assert _error(response.json())[0] == "not_found"


async def test_method_not_allowed_uses_error_shape() -> None:
    async with client_for(app_with(make_resources())) as client:
        response = await client.post("/healthz")
    assert response.status_code == 405
    assert _error(response.json())[0] == "method_not_allowed"


async def test_unexpected_errors_never_leak_details() -> None:
    app = app_with(make_resources())

    @app.get("/boom")
    async def boom() -> None:  # pyright: ignore[reportUnusedFunction]
        raise RuntimeError("secret internals at /app/janus/x.py line 3")

    async with client_for(app) as client:
        response = await client.get("/boom")
    assert response.status_code == 500
    code, message = _error(response.json())
    assert code == "internal" and "secret" not in message and "Traceback" not in response.text


# ---- health ----------------------------------------------------------------------------


class _Down:
    async def fetchval(self, sql: str) -> int:
        raise OSError("db down")

    async def ping(self) -> bool:
        raise ConnectionError("redis down")


class _Up:
    async def fetchval(self, sql: str) -> int:
        return 1

    async def ping(self) -> bool:
        return True


@pytest.mark.parametrize(
    ("pool", "redis", "expected"),
    [
        (None, None, {"status": "ok", "db": "not_configured", "redis": "not_configured"}),
        (_Up(), _Up(), {"status": "ok", "db": "ok", "redis": "ok"}),
        (_Down(), _Up(), {"status": "degraded", "db": "down", "redis": "ok"}),
        (_Up(), _Down(), {"status": "degraded", "db": "ok", "redis": "down"}),
    ],
)
async def test_healthz(pool: Any, redis: Any, expected: dict[str, str]) -> None:
    async with client_for(app_with(make_resources(pool=pool, redis=redis))) as client:
        response = await client.get("/healthz")
    assert response.status_code == 200 and response.json() == expected


# ---- JWT verification --------------------------------------------------------------------


def _verifier(keys: Keys, **settings: Any) -> JwtVerifier:
    return make_resources(api_settings(**settings), keys=keys).verifier


async def test_es256_and_rs256_tokens_verify_via_jwks() -> None:
    keys = Keys()
    verifier = _verifier(keys)
    user = await verifier.verify(es256_token(keys))
    assert user.id == USER_A and not user.is_anonymous
    assert (await verifier.verify(rs256_token(keys))).id == USER_A
    assert keys.jwks_requests == 1  # cached


async def test_hs256_legacy_secret_verifies() -> None:
    assert (await _verifier(Keys()).verify(hs256_token())).id == USER_A


async def test_hs256_rejected_without_legacy_secret() -> None:
    with pytest.raises(InvalidTokenError, match="HS256"):
        await _verifier(Keys(), supabase_jwt_secret="").verify(hs256_token())


@pytest.mark.parametrize(
    "token_over",
    [
        {"exp": 1},  # long expired
        {"aud": "anon"},
        {"iss": "https://other.supabase.co/auth/v1"},
        {"sub": "not-a-uuid"},
        {"role": "service_role"},
    ],
)
async def test_bad_claims_are_rejected(token_over: dict[str, Any]) -> None:
    keys = Keys()
    with pytest.raises(InvalidTokenError):
        await _verifier(keys).verify(es256_token(keys, **token_over))


async def test_wrong_signature_and_alg_none_are_rejected() -> None:
    keys, other = Keys(), Keys()
    verifier = _verifier(keys)
    with pytest.raises(InvalidTokenError):
        await verifier.verify(es256_token(other))  # same kid, different key
    with pytest.raises(InvalidTokenError):
        await verifier.verify(hs256_token(secret="x" * 40))
    unsigned = "eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0." + es256_token(keys).split(".")[1] + "."
    with pytest.raises(InvalidTokenError, match="not allowed"):
        await verifier.verify(unsigned)
    with pytest.raises(InvalidTokenError):
        await verifier.verify("not-a-jwt")


async def test_hs256_token_signed_with_public_key_is_rejected() -> None:
    """Algorithm confusion: an HS256 token may only be checked with the HS256 secret."""
    keys = Keys()
    jwk = keys.jwks()["keys"][0]
    with pytest.raises(InvalidTokenError):
        await _verifier(keys).verify(hs256_token(secret=str(jwk)))


async def test_unknown_kid_refetches_jwks_once(monkeypatch: pytest.MonkeyPatch) -> None:
    keys = Keys()
    keys.published = {"ec-1"}
    verifier = _verifier(keys)
    await verifier.verify(es256_token(keys))
    with pytest.raises(InvalidTokenError, match="unknown signing key"):
        await verifier.verify(rs256_token(keys))  # within 30 s of the last fetch: no refetch
    assert keys.jwks_requests == 1
    monkeypatch.setattr(auth_module, "_MIN_REFETCH_S", 0.0)
    keys.published = {"ec-1", "rsa-1"}  # key rotation
    assert (await verifier.verify(rs256_token(keys))).id == USER_A
    assert keys.jwks_requests == 2


async def test_jwks_outage() -> None:
    keys = Keys()
    keys.jwks_up = False
    with pytest.raises(AuthUnavailableError):
        await _verifier(keys).verify(es256_token(keys))


async def test_anonymous_supabase_sign_in_is_flagged() -> None:
    keys = Keys()
    user = await _verifier(keys).verify(es256_token(keys, is_anonymous=True))
    assert user.is_anonymous


async def test_auth_not_configured() -> None:
    with pytest.raises(AuthUnavailableError):
        await _verifier(Keys(), supabase_url="").verify(hs256_token())


# ---- dependencies ----------------------------------------------------------------------------


def _whoami_app(keys: Keys) -> Any:
    app = app_with(make_resources(keys=keys))

    @app.get("/whoami")
    async def whoami(user: OptionalUser) -> dict[str, Any]:  # pyright: ignore[reportUnusedFunction]
        return {"user": user.id if user else None}

    @app.get("/mine")
    async def mine(user: RequiredUser) -> dict[str, Any]:  # pyright: ignore[reportUnusedFunction]
        return {"user": user.id}

    return app


async def test_optional_and_required_user() -> None:
    keys = Keys()
    token = es256_token(keys)
    async with client_for(_whoami_app(keys)) as client:
        anon = await client.get("/whoami")
        signed = await client.get("/whoami", headers={"Authorization": f"Bearer {token}"})
        bad = await client.get("/whoami", headers={"Authorization": "Bearer nope"})
        required_anon = await client.get("/mine")
        required_ok = await client.get("/mine", headers={"Authorization": f"Bearer {token}"})
        anon_session = await client.get(
            "/mine", headers={"Authorization": f"Bearer {es256_token(keys, is_anonymous=True)}"}
        )
    assert anon.json() == {"user": None} and signed.json() == {"user": USER_A}
    assert bad.status_code == 401 and _error(bad.json())[0] == "invalid_token"
    assert "secret" not in bad.text
    assert required_anon.status_code == 401 and _error(required_anon.json())[0] == "unauthorized"
    assert required_ok.json() == {"user": USER_A}
    assert anon_session.status_code == 401


async def test_jwks_outage_is_503_not_401() -> None:
    keys = Keys()
    keys.jwks_up = False
    async with client_for(_whoami_app(keys)) as client:
        response = await client.get(
            "/whoami", headers={"Authorization": f"Bearer {es256_token(keys)}"}
        )
    assert response.status_code == 503 and _error(response.json())[0] == "auth_unavailable"


def test_claims_helper_matches_supabase_shape() -> None:
    assert {"sub", "aud", "iss", "exp", "role"} <= set(claims())

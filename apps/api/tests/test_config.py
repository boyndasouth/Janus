from typing import Any

import pytest

from janus.core.config import Settings, assert_production_ready, production_problems


def test_csv_env_vars_are_split(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SSRF_ALLOWED_PORTS", "80, 443,8443")
    monkeypatch.setenv("SSRF_DEV_ALLOW_HOSTS", "Fixtures,localhost")
    monkeypatch.setenv("AXE_TAGS", "wcag2a,wcag2aa")
    s = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
    assert s.ssrf_allowed_ports == [80, 443, 8443]
    assert s.ssrf_dev_allow_hosts == ["fixtures", "localhost"]
    assert s.axe_tags == ["wcag2a", "wcag2aa"]


def test_defaults_are_production_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("SSRF_DEV_ALLOW_HOSTS", "SSRF_ALLOWED_PORTS", "NAV_TIMEOUT_MS"):
        monkeypatch.delenv(var, raising=False)
    s = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
    assert s.ssrf_dev_allow_hosts == []
    assert s.ssrf_allowed_ports == [80, 443]
    assert s.nav_timeout_ms == 20_000


def test_supabase_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPABASE_URL", " https://ref.supabase.co/ ")
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_x")
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000, https://janus.example")
    s = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
    assert s.supabase_url == "https://ref.supabase.co"
    assert s.supabase_issuer == "https://ref.supabase.co/auth/v1"
    assert s.supabase_jwks_url == "https://ref.supabase.co/auth/v1/.well-known/jwks.json"
    assert s.supabase_service_role_key == "sb_secret_x"
    assert s.cors_allowed_origins == ["http://localhost:3000", "https://janus.example"]


def test_queue_defaults_fit_upstash(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("ARQ_POLL_DELAY_S", "WORKER_MAX_JOBS", "RATE_LIMIT_ANON_PER_HOUR"):
        monkeypatch.delenv(var, raising=False)
    s = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
    assert s.arq_poll_delay_s == 15.0  # docs/DECISIONS.md: Upstash free-tier command budget
    assert s.worker_max_jobs == 1
    assert s.rate_limit_anon_per_hour == 3 and s.rate_limit_user_per_hour == 10


# ---- production guard ----------------------------------------------------------------------


def _prod(**over: Any) -> Settings:
    base: dict[str, Any] = {
        "app_env": "production",
        "ip_hash_salt": "x" * 32,
        "trusted_proxy_hops": 1,
        "cors_allowed_origins": ["https://janus.vercel.app"],
        "database_url": "postgresql://db/postgres",
        "redis_url": "redis://redis:6379/0",
    }
    return Settings(_env_file=None, **(base | over))  # pyright: ignore[reportCallIssue]


def test_production_settings_pass() -> None:
    assert production_problems(_prod()) == []
    assert_production_ready(_prod())


@pytest.mark.parametrize(
    ("override", "problem"),
    [
        ({"ssrf_dev_allow_hosts": ["fixtures"]}, "SSRF_DEV_ALLOW_HOSTS"),
        ({"ip_hash_salt": ""}, "IP_HASH_SALT"),
        ({"trusted_proxy_hops": 0}, "TRUSTED_PROXY_HOPS"),
        ({"cors_allowed_origins": ["http://localhost:3000"]}, "CORS_ALLOWED_ORIGINS"),
        ({"cors_allowed_origins": ["*"]}, "CORS_ALLOWED_ORIGINS"),
        ({"llm_cassette_mode": "replay"}, "LLM_CASSETTE_MODE"),
        ({"redis_url": ""}, "REDIS_URL"),
    ],
)
def test_production_refuses_dev_settings(override: dict[str, Any], problem: str) -> None:
    settings = _prod(**override)
    with pytest.raises(RuntimeError, match=problem):
        assert_production_ready(settings)


def test_development_is_not_checked() -> None:
    assert_production_ready(Settings(_env_file=None, ssrf_dev_allow_hosts=["fixtures"]))  # pyright: ignore[reportCallIssue]


def test_app_refuses_to_start_with_dev_settings_in_production() -> None:
    from janus.main import create_app

    with pytest.raises(RuntimeError, match="SSRF_DEV_ALLOW_HOSTS"):
        create_app(_prod(ssrf_dev_allow_hosts=["fixtures"]))

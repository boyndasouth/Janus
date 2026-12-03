import pytest

from janus.core.config import Settings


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

import pytest

from curbcut.core.config import Settings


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

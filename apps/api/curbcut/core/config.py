"""Runtime configuration. Every limit, timeout, model name and URL comes from env vars."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_PACKAGE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    # Crawler / browser
    user_agent: str = "CurbCutBot/0.1 (+https://curbcut.example/bot)"
    nav_timeout_ms: int = 20_000
    http_timeout_s: float = 10.0
    max_redirects: int = 5
    viewport_width: int = 1280
    viewport_height: int = 800

    # Limits
    page_budget_anon: int = 5
    page_budget_auth: int = 15
    crawl_max_candidates: int = 50
    crawl_max_sitemap_urls: int = 500
    crawl_max_bytes: int = 2_000_000
    max_tabs: int = 60

    # Detection
    axe_path: Path = _PACKAGE_DIR / "vendor" / "axe.min.js"
    axe_tags: Annotated[list[str], NoDecode] = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]
    axe_include_best_practice: bool = True
    focus_diff_min_pixels: int = 10
    generic_link_texts: Annotated[list[str], NoDecode] = [
        "click here",
        "here",
        "read more",
        "more",
        "learn more",
        "link",
        "this",
    ]

    # SSRF
    ssrf_allowed_ports: Annotated[list[int], NoDecode] = [80, 443]
    ssrf_dev_allow_hosts: Annotated[list[str], NoDecode] = []

    @field_validator(
        "axe_tags",
        "generic_link_texts",
        "ssrf_allowed_ports",
        "ssrf_dev_allow_hosts",
        mode="before",
    )
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @field_validator("ssrf_dev_allow_hosts", "generic_link_texts", mode="after")
    @classmethod
    def _lower(cls, value: list[str]) -> list[str]:
        return [v.lower() for v in value]


@lru_cache
def get_settings() -> Settings:
    return Settings()

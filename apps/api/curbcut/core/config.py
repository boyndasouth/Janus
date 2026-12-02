"""Runtime configuration. Every limit, timeout, model name and URL comes from env vars."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_PACKAGE_DIR = Path(__file__).resolve().parent.parent
_REPO_DIR = _PACKAGE_DIR.parent.parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    # Crawler / browser
    user_agent: str = "CurbCutBot/0.1 (+https://curbcut.example/bot)"
    nav_timeout_ms: int = 20_000
    nav_wait_until: Literal["commit", "domcontentloaded", "load", "networkidle"] = (
        "domcontentloaded"
    )
    """Navigation is done when this fires; slow subresources then get only the settle time."""
    nav_settle_ms: int = 1_500
    """After navigation, wait up to this long for the load event (returns early if it fires)."""
    nav_retries: int = 1
    """Extra navigation attempts after a timeout."""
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
    max_concurrent_pages: int = 1
    """Pages audited at the same time within one scan."""
    page_collection_parallelism: int = 1
    """Collectors (axe+aria / keyboard / images) run at once per page, each in its own browser
    context. 1 = one after another."""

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

    # Vision (image capture for the Vision Inspector)
    max_vision_images_per_page: int = 3
    vision_max_image_px: int = 768
    """Longest side of an image sent to the vision model (bounds tokens per image)."""
    vision_min_image_px: int = 32
    """Shortest side; smaller crops are upscaled/padded (Groq rejects images under 32 px)."""
    generic_alt_texts: Annotated[list[str], NoDecode] = [
        "image",
        "img",
        "photo",
        "picture",
        "graphic",
        "icon",
        "spacer",
        "untitled",
        "placeholder",
    ]
    alt_max_chars: int = 150

    # LLM routing. LiteLLM model strings: "gemini/<model>", "groq/<model>", "openrouter/<model>"
    llm_primary_model: str = ""
    llm_fallback_models: Annotated[list[str], NoDecode] = []
    llm_vision_model: str = ""
    """Defaults to llm_primary_model."""
    llm_vision_fallback_models: Annotated[list[str], NoDecode] = []
    """Defaults to the fallbacks LiteLLM knows to be vision-capable."""
    llm_num_retries: int = 2
    llm_rate_limit_retries: int = 3
    llm_allowed_fails: int = 3
    llm_cooldown_s: float = 30.0
    llm_timeout_s: float = 60.0
    llm_max_concurrency: int = 2
    llm_max_output_tokens: int = 4096
    llm_error_max_chars: int = 1_000
    """Provider error text kept in events, notices and quota stops (redacted, then capped)."""
    llm_quota_reset_zones: Annotated[list[str], NoDecode] = [
        "gemini=America/Los_Angeles",
        "openrouter=UTC",
    ]
    """provider=IANA zone: a provider's daily quota resets at midnight in that zone."""
    llm_quota_reset_default_zone: str = "UTC"
    llm_cassette_mode: Literal["off", "replay", "record", "record_missing"] = "off"
    llm_cassette_dir: Path = _REPO_DIR / "evals" / "cassettes"

    agent_max_input_chars: int = 12_000
    """Cap on each large prompt input (aria snapshot, focus order, candidates)."""

    # Triage
    triage_top_n: int = 8
    """Clusters selected for remediation (SPEC §6, Triage Lead)."""

    # Remediation (Fix Author + Verifier)
    fix_batch_size: int = 4
    """Clusters per Fix Author call (1 = one call per issue)."""
    fix_max_retries: int = 2
    """Retries after a rejected fix (SPEC §6: max 2); then the issue needs a human."""
    fix_max_element_chars: int = 1_500
    """Elements longer than this are shown as their opening tag only (attribute edits only)."""
    fix_context_chars: int = 200
    fix_max_diff_chars: int = 600
    fix_max_css_chars: int = 800
    fix_feedback_chars: int = 600
    """Cap on the rejection reason fed back to the Fix Author."""
    fix_round_reserve_s: float = 45.0
    """Seconds a fix round (authoring + verification) needs; no new round starts without it."""
    report_reserve_s: float = 30.0
    """Seconds always kept for the final re-audit and the report."""
    verify_max_pages_per_fix: int = 2
    verify_parallelism: int = 2
    evidence_dir: Path = Path("evidence")
    """Before/after screenshots (local; Supabase Storage in Milestone 4)."""

    # Reporting
    honesty_banned_phrases: Annotated[list[str], NoDecode] = [
        "compliant",
        "fully accessible",
        "ADA certified",
        "ADA-certified",
    ]
    """Never allowed anywhere in a report (substring match, case-insensitive)."""

    # Budgets (per scan)
    max_tokens_per_scan: int = 200_000
    max_scan_seconds: float = 300.0
    max_llm_requests_per_scan: int = 40
    """LLM requests (including validation retries) per scan; protects daily free quotas."""

    # Database (Supabase Postgres; use the pooler connection string)
    database_url: str = ""
    db_statement_cache_size: int = 0
    """0 for Supabase's transaction pooler (pgbouncer can't hold prepared statements)."""
    db_pool_max_size: int = 5
    db_command_timeout_s: float = 10.0

    # SSRF
    ssrf_allowed_ports: Annotated[list[int], NoDecode] = [80, 443]
    ssrf_dev_allow_hosts: Annotated[list[str], NoDecode] = []

    @field_validator(
        "axe_tags",
        "generic_link_texts",
        "generic_alt_texts",
        "llm_fallback_models",
        "llm_vision_fallback_models",
        "llm_quota_reset_zones",
        "honesty_banned_phrases",
        "ssrf_allowed_ports",
        "ssrf_dev_allow_hosts",
        mode="before",
    )
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @field_validator("llm_primary_model", "llm_vision_model", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("llm_quota_reset_zones", mode="after")
    @classmethod
    def _check_zones(cls, value: list[str]) -> list[str]:
        for entry in value:
            provider, sep, zone = entry.partition("=")
            if not sep or not provider.strip():
                raise ValueError(f"expected provider=Zone, got {entry!r}")
            _zone(zone.strip())
        return value

    @field_validator("llm_quota_reset_default_zone", mode="after")
    @classmethod
    def _check_zone(cls, value: str) -> str:
        _zone(value)
        return value

    @property
    def quota_reset_zones(self) -> dict[str, str]:
        return {
            p.strip(): z.strip()
            for p, _, z in (e.partition("=") for e in self.llm_quota_reset_zones)
        }

    @field_validator(
        "ssrf_dev_allow_hosts", "generic_link_texts", "generic_alt_texts", mode="after"
    )
    @classmethod
    def _lower(cls, value: list[str]) -> list[str]:
        return [v.lower() for v in value]


def _zone(name: str) -> None:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unknown time zone {name!r}") from exc


@lru_cache
def get_settings() -> Settings:
    return Settings()

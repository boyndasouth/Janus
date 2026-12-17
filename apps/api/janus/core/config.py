"""Runtime configuration. Every limit, timeout, model name and URL comes from env vars."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_PACKAGE_DIR = Path(__file__).resolve().parent.parent
_REPO_DIR = _PACKAGE_DIR.parent.parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    # Crawler / browser
    user_agent: str = "JanusBot/0.1 (+https://janus.example/bot)"
    nav_timeout_ms: int = 20_000
    nav_wait_until: Literal["commit", "domcontentloaded", "load", "networkidle"] = (
        "domcontentloaded"
    )
    """Navigation is done when this fires; slow subresources then get only the settle time."""
    nav_settle_ms: int = 1_500
    """After navigation, wait up to this long for the load event (returns early if it fires)."""
    nav_idle_ms: int = 2_500
    """Then up to this long for fetch/XHR/script requests to finish (single-page apps loading
    their data; images, beacons and media are ignored); 0 turns the wait off."""
    nav_idle_quiet_ms: int = 100
    """...with none started or ended for this long (a chained fetch starts right away)."""
    nav_dom_quiet_ms: int = 300
    nav_dom_quiet_max_ms: int = 2_000
    """Then until no node or text changed for NAV_DOM_QUIET_MS (counted from document start),
    at most NAV_DOM_QUIET_MAX_MS (late rendering); 0 turns the wait off."""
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
    crawl_max_robots_origins: int = 5
    """robots.txt files read per crawl (start host included). Pages on further hosts of the
    same site are skipped, never crawled unchecked."""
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
    fix_label_source_chars: int = 80
    """Longest visible text next to a form control offered as a label source."""
    fix_max_diff_chars: int = 600
    fix_max_css_chars: int = 800
    fix_max_style_rules: int = 4
    """Page rules (setting colour / outline / shadow) shown per element a CSS fix may change."""
    fix_feedback_chars: int = 600
    """Cap on the rejection reason fed back to the Fix Author."""
    fix_round_reserve_s: float = 45.0
    """Seconds a fix round (authoring + verification) needs; no new round starts without it."""
    report_reserve_s: float = 30.0
    """Seconds always kept for the final re-audit and the report."""
    verify_max_pages_per_fix: int = 2
    verify_parallelism: int = 2
    evidence_dir: Path = Path("evidence")
    """Local working dir for before/after screenshots; uploaded to Supabase Storage (and the
    local copy removed) when SUPABASE_URL is set."""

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
    tool_timeout_s: float = 60.0
    """Time limit for one check on one page (axe, aria snapshot, keyboard walk, images)."""
    keyboard_walk_max_s: float = 40.0
    """The keyboard walk stops tabbing after this long and keeps its stops (ended_by
    time_limit), so a huge page gives a partial walk instead of hitting TOOL_TIMEOUT_S."""
    max_llm_requests_per_scan: int = 40
    """LLM requests (including validation retries) per scan; protects daily free quotas."""

    # Database (Supabase Postgres; use the pooler connection string)
    database_url: str = ""
    db_statement_cache_size: int = 0
    """0 for Supabase's transaction pooler (pgbouncer can't hold prepared statements)."""
    db_pool_max_size: int = 5
    db_command_timeout_s: float = 10.0

    # Supabase (Auth JWT verification + Storage). Empty URL = no auth, local evidence only.
    supabase_url: str = ""
    supabase_service_role_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "SUPABASE_SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY", "supabase_service_role_key"
        ),
    )
    """Secret (sb_secret_…) or legacy service_role key; server-side only (Storage)."""
    supabase_jwt_secret: str = ""
    """Legacy HS256 secret. Tokens signed with asymmetric keys are verified via JWKS."""
    supabase_jwt_audience: str = "authenticated"
    jwks_cache_s: float = 600.0
    supabase_http_timeout_s: float = 10.0

    # Evidence screenshots (Supabase Storage when SUPABASE_URL is set)
    evidence_bucket: str = "evidence"
    evidence_signed_url_ttl_s: int = 3_600
    evidence_retention_days_anon: int = 7

    # Report PDF export (rendered by the API's Chromium, cached in the evidence bucket)
    pdf_render_timeout_s: float = 30.0
    pdf_lock_wait_s: float = 10.0
    """How long a request waits for another render to finish before 503 pdf_busy."""
    pdf_max_screenshots: int = 12
    pdf_max_screenshot_bytes: int = 1_500_000

    # API
    cors_allowed_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000"]
    rate_limit_anon_per_hour: int = 3
    rate_limit_user_per_hour: int = 10
    scan_cache_hours: float = 24.0
    """The same normalized URL within this window returns the existing scan."""
    trusted_proxy_hops: int = 0
    """Proxies in front of the API that append to X-Forwarded-For (0 = use the socket peer)."""
    ip_hash_salt: str = ""
    """Secret salt for hashing client IPs in rate-limit keys (raw IPs are never stored)."""
    max_queue_depth: int = 20
    """Queued scans beyond this are refused (503 queue_full)."""
    sse_poll_s: float = 1.0
    sse_heartbeat_s: float = 15.0
    sse_max_seconds: float = 900.0
    sse_batch_size: int = 200

    # Deployment
    app_env: Literal["development", "production"] = "development"
    """production: the api and worker refuse to start with dev-only settings
    (`production_problems`)."""
    worker_health_check_s: int = Field(default=60, ge=10)
    """arq writes a health key this often; `arq … --check` (the prod healthcheck) reads it."""

    # Observability (Langfuse over OTLP/HTTP; off unless all three are set)
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = ""
    """The Langfuse region URL from the project settings, e.g. https://cloud.langfuse.com."""
    trace_sample_rate: float = Field(default=1.0, ge=0.0, le=1.0)

    # Queue / worker (arq). Local Redis in dev and tests; Upstash only when deployed.
    redis_url: str = ""
    arq_queue_name: str = "arq:queue"
    arq_poll_delay_s: float = 15.0
    """Seconds between queue polls. 15 keeps an idle worker within Upstash's free tier
    (see docs/DECISIONS.md); compose sets 0.5 for the local Redis."""
    worker_max_jobs: int = 1
    """Scans one worker runs at once (global concurrency = workers x this; SPEC max 2)."""
    job_timeout_grace_s: float = 120.0
    """Added to MAX_SCAN_SECONDS for the job timeout (browser start, persistence, uploads)."""
    worker_heartbeat_s: float = 30.0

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
        "cors_allowed_origins",
        mode="before",
    )
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @field_validator("supabase_url", mode="after")
    @classmethod
    def _no_trailing_slash(cls, value: str) -> str:
        return value.strip().rstrip("/")

    @property
    def supabase_issuer(self) -> str:
        return f"{self.supabase_url}/auth/v1"

    @property
    def supabase_jwks_url(self) -> str:
        return f"{self.supabase_url}/auth/v1/.well-known/jwks.json"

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


_LOCAL_ORIGIN = ("localhost", "127.0.0.1", "0.0.0.0", "[::1]")  # noqa: S104 (a pattern, not a bind)


def production_problems(settings: Settings) -> list[str]:
    """Settings that are fine in development but unsafe in production (names only, no values)."""
    problems: list[str] = []
    if settings.ssrf_dev_allow_hosts:
        problems.append("SSRF_DEV_ALLOW_HOSTS must be empty (it skips SSRF checks)")
    if not settings.ip_hash_salt:
        problems.append("IP_HASH_SALT must be set (anonymous rate-limit keys)")
    if settings.trusted_proxy_hops < 1:
        problems.append("TRUSTED_PROXY_HOPS must count the reverse proxy (at least 1)")
    if any(o == "*" or any(h in o for h in _LOCAL_ORIGIN) for o in settings.cors_allowed_origins):
        problems.append("CORS_ALLOWED_ORIGINS must list only the public web origin(s)")
    if not settings.cors_allowed_origins:
        problems.append("CORS_ALLOWED_ORIGINS must list the public web origin")
    if settings.llm_cassette_mode != "off":
        problems.append("LLM_CASSETTE_MODE must be off")
    if not settings.database_url or not settings.redis_url:
        problems.append("DATABASE_URL and REDIS_URL must be set")
    return problems


def assert_production_ready(settings: Settings) -> None:
    """Raise at startup when APP_ENV=production and a dev-only setting is present."""
    if settings.app_env != "production":
        return
    problems = production_problems(settings)
    if problems:
        raise RuntimeError("refusing to start in production: " + "; ".join(problems))


@lru_cache
def get_settings() -> Settings:
    return Settings()

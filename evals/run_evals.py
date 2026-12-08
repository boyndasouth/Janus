"""Fixture evals (SPEC §11): run scans on fixture pages and score them against
fixtures/expected.yaml. Writes evals/results/latest.json.

    # smoke (CI): fixtures 01, 03, 04 replayed from cassettes; no network, no LLM cost
    docker compose run --rm api uv run python /evals/run_evals.py --smoke

    # full: every fixture with the configured models (real requests; run sparingly)
    docker compose run --rm -e LLM_CASSETTE_MODE=record_missing api \\
        uv run python /evals/run_evals.py --full

    # nightly (CI): the full run replayed with the models it was recorded with; no provider
    # calls, no keys. Compare with the committed run: scripts/check_eval_gate.py --baseline
    uv run python /evals/run_evals.py --full --mini-site --cost-scan --replay --out /tmp/full.json

Exit codes: 0 ok, 1 honesty violations, 2 a cassette is missing (re-record).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import threading
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from janus.core.config import Settings
from janus.core.events import ScanEvent
from janus.evaluation import ScanMetrics, load_expected, scan_metrics, summarize
from janus.flows.run import run_scan
from janus.llm.errors import CassetteMissError
from janus.render import render_scan

HERE = Path(__file__).resolve().parent
SMOKE_PAGES = ["01-form-labels.html", "03-focus-trap-modal.html", "04-div-button-images.html"]
MINI_SITE = ("site/index.html", 2)
"""The mini-site start page and page budget (as recorded: `cli scan … --pages 2`)."""
COST_SCAN_PAGES = 5
"""SPEC §11 tracks tokens and seconds per 5-page scan: one mini-site scan with this budget,
reported on its own (`scan_5_pages_*`) and kept out of every other metric."""


def fixtures_dir() -> Path:
    env = os.environ.get("FIXTURES_DIR")
    return Path(env) if env else HERE.parent / "fixtures"


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass


@contextmanager
def serve(directory: Path) -> Generator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(directory)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


class _NoNetwork:
    async def acompletion(self, **kw: Any) -> Any:
        raise AssertionError(f"smoke evals must not call a provider ({kw.get('metadata')})")


async def _quiet_emit(
    scan_id: str, type: str, agent: str, payload: dict[str, Any] | None = None
) -> ScanEvent:
    return ScanEvent(
        scan_id=scan_id, ts=datetime.now(UTC), type=type, agent=agent, payload=payload or {}
    )


def recorded_models(path: Path) -> dict[str, Any]:
    """The models a committed run used (its `models` block), so a replay asks for the same
    ones without any configuration or keys."""
    models = json.loads(path.read_text(encoding="utf-8"))["models"]
    return {
        "llm_primary_model": models["primary"],
        "llm_fallback_models": list(models["fallbacks"]),
        "llm_vision_model": models["vision"],
        "llm_vision_fallback_models": list(models.get("vision_fallbacks", [])),
    }


def eval_settings(smoke: bool, replay_of: Path | None = None) -> Settings:
    base = Settings()
    update: dict[str, Any] = {"ssrf_dev_allow_hosts": [*base.ssrf_dev_allow_hosts, "127.0.0.1"]}
    if replay_of is not None:
        update |= recorded_models(replay_of) | {
            "llm_cassette_mode": "replay",
            "evidence_dir": Path(tempfile.gettempdir()) / "janus-eval-evidence",
        }
    if smoke:
        update |= {
            "llm_primary_model": "gemini/recorded",
            "llm_fallback_models": [],
            "llm_vision_model": "",
            "llm_vision_fallback_models": [],
            "llm_cassette_mode": "replay",
            "evidence_dir": Path(tempfile.gettempdir()) / "janus-eval-evidence",
        }
    return base.model_copy(update=update)


async def run(
    pages: list[str],
    smoke: bool,
    mini_site: bool = False,
    settings: Settings | None = None,
    offline: bool = False,
) -> list[ScanMetrics]:
    settings = settings or eval_settings(smoke)
    expected = load_expected(fixtures_dir() / "expected.yaml")
    runs: list[tuple[Path, str, int]] = [(fixtures_dir(), page, 1) for page in pages]
    if mini_site:
        site, budget = MINI_SITE
        runs.append((fixtures_dir() / Path(site).parent, Path(site).name, budget))
    results: list[ScanMetrics] = []
    for root, page, budget in runs:
        with serve(root) as base:  # the site is served at its own root, as in compose
            state = await run_scan(
                f"{base}/{page}",
                settings=settings,
                page_budget=budget,
                emit=_quiet_emit,
                router=_NoNetwork() if smoke or offline else None,
            )
        text = render_scan(state, max_attempts=1 + settings.fix_max_retries)
        name = page if root == fixtures_dir() else MINI_SITE[0]
        results.append(scan_metrics(name, state, expected.get(name), text))
    return results


async def cost_scan(settings: Settings, offline: bool) -> ScanMetrics:
    """One 5-page scan of the mini-site, measured for cost (tokens, requests, seconds)."""
    site = fixtures_dir() / Path(MINI_SITE[0]).parent
    with serve(site) as base:
        state = await run_scan(
            f"{base}/{Path(MINI_SITE[0]).name}",
            settings=settings,
            page_budget=COST_SCAN_PAGES,
            emit=_quiet_emit,
            router=_NoNetwork() if offline else None,
        )
    text = render_scan(state, max_attempts=1 + settings.fix_max_retries)
    return scan_metrics(f"{MINI_SITE[0]} ({COST_SCAN_PAGES} pages)", state, None, text)


def cost_summary(m: ScanMetrics) -> dict[str, Any]:
    return {
        "scan_5_pages_audited": m.pages_audited,
        "scan_5_pages_requests": m.requests,
        "scan_5_pages_tokens": m.tokens,
        "scan_5_pages_seconds": round(m.seconds, 1),
    }


def _table(results: list[ScanMetrics], summary: dict[str, Any]) -> str:
    lines = [
        f"{'page':<28} {'tried':>5} {'verif':>5} {'verifiable':>10} {'false':>5} "
        f"{'seeds ok':>9} {'req':>4}"
    ]
    for r in results:
        graded = [s for s in r.seeds if s.ok is not None]
        ok = f"{sum(bool(s.ok) for s in graded)}/{len(graded)}"
        verifiable = f"{r.verified_verifiable}/{r.attempted_verifiable}"
        lines.append(
            f"{r.page:<28} {r.attempted:>5} {r.verified:>5} {verifiable:>10} "
            f"{r.false_verified:>5} {ok:>9} {r.requests:>4}"
        )
        for s in r.seeds:
            if s.ok is False:
                issue = (
                    f" (issue: {s.outcome_issue_level})"
                    if s.outcome_issue_level and s.outcome_issue_level != s.outcome
                    else ""
                )
                lines.append(f"    {s.seed}: expected {s.expected}, got {s.outcome}{issue}")
    lines.append("")
    lines += [f"{k}: {v}" for k, v in summary.items()]
    lines.append(
        "fix_verified_rate counts every attempt; fix_verified_rate_verifiable leaves out issues "
        "that always need a human by design (alt text, specialist judgments). The target "
        f"({summary['fix_verified_target']}) applies to the second. expectation_match grades "
        "each seed by its own findings; expectation_match_issue_level by its issue's status."
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="run_evals")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--smoke", action="store_true", help="Fixtures 01/03/04 from cassettes.")
    mode.add_argument("--full", action="store_true", help="Every fixture, configured models.")
    parser.add_argument("--pages", nargs="*", help="Only these fixture pages.")
    parser.add_argument(
        "--mini-site", action="store_true", help="Also scan the mini-site (2 pages, crawl planner)."
    )
    parser.add_argument(
        "--cost-scan",
        action="store_true",
        help=f"Also measure one {COST_SCAN_PAGES}-page scan of the mini-site (scan_5_pages_*).",
    )
    parser.add_argument(
        "--replay",
        action="store_true",
        help="With --full: replay from cassettes with the models of --recorded, never calling a "
        "provider (a missing cassette fails the run).",
    )
    parser.add_argument(
        "--recorded",
        type=Path,
        default=HERE / "results" / "latest.json",
        help="The committed run whose models --replay uses.",
    )
    parser.add_argument("--out", type=Path, default=HERE / "results" / "latest.json")
    args = parser.parse_args(argv)
    if args.replay and not args.full:
        parser.error("--replay goes with --full (--smoke always replays)")

    expected = load_expected(fixtures_dir() / "expected.yaml")
    pages = args.pages or (SMOKE_PAGES if args.smoke else sorted(expected))
    settings = eval_settings(args.smoke, args.recorded if args.replay else None)
    try:
        results = asyncio.run(
            run(
                pages,
                smoke=args.smoke,
                mini_site=args.mini_site,
                settings=settings,
                offline=args.replay,
            )
        )
        cost = (
            asyncio.run(cost_scan(settings, offline=args.smoke or args.replay))
            if args.cost_scan
            else None
        )
    except CassetteMissError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    summary = summarize(results) | (cost_summary(cost) if cost else {})
    out = {
        "mode": "smoke" if args.smoke else "full",
        "ran_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "models": {
            "primary": settings.llm_primary_model,
            "fallbacks": settings.llm_fallback_models,
            "vision": settings.llm_vision_model,
            "vision_fallbacks": settings.llm_vision_fallback_models,
        },
        "cassette_mode": settings.llm_cassette_mode,
        "summary": summary,
        "pages": [r.model_dump() for r in results],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(_table(results, summary))
    print(f"\nwrote {args.out}")
    return 1 if summary["honesty_violations"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

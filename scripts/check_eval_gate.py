"""Fail CI when an eval run breaks a hard rule (SPEC §11).

    python3 scripts/check_eval_gate.py /tmp/smoke.json
    python3 scripts/check_eval_gate.py --baseline evals/results/latest.json /tmp/full.json

Gates: no honesty violations, no false verifies, every fixture expectation matched, and the
fix-verified rate over verifiable attempts at or above its target.

With --baseline (the nightly full replay): the run must reproduce the committed run. Every
summary metric and every seed's outcome must equal the baseline's, except timings (a replay
measures only the tools). Full runs have known misses, so the expectation-match gate is replaced
by that comparison. A difference means the code changed what a recorded scan does without the
committed results (and maybe the cassettes) being regenerated.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

TIMING_KEYS = {"median_page_seconds", "est_seconds_per_5_page_scan", "scan_5_pages_seconds"}


def problems(summary: dict[str, object], full: bool = False) -> list[str]:
    out: list[str] = []

    def num(key: str) -> float:
        value = summary.get(key)
        if not isinstance(value, int | float):
            out.append(f"{key} missing")
            return float("nan")
        return float(value)

    if num("honesty_violations") != 0:
        out.append(f"honesty_violations = {summary.get('honesty_violations')}")
    if num("false_verify_rate") != 0:
        out.append(f"false_verify_rate = {summary.get('false_verify_rate')}")
    if not full and num("expectation_match") < 1.0:
        out.append(f"expectation_match = {summary.get('expectation_match')} (< 1.0)")
    rate, target = num("fix_verified_rate_verifiable"), num("fix_verified_target")
    if rate < target:
        out.append(f"fix_verified_rate_verifiable = {rate} (< target {target})")
    if num("requests") <= 0:
        out.append("no model requests: the scans ran without AI (models not configured?)")
    return out


def _seeds(run: dict[str, Any]) -> dict[tuple[str, str], str | None]:
    return {(p["page"], s["seed"]): s.get("outcome") for p in run["pages"] for s in p["seeds"]}


def differences(run: dict[str, Any], baseline: dict[str, Any]) -> list[str]:
    """What the run does differently from the committed run it replays."""
    out: list[str] = []
    for key, want in baseline["summary"].items():
        if key in TIMING_KEYS:
            continue
        got = run["summary"].get(key)
        if got != want:
            out.append(f"{key}: {got} (committed run: {want})")
    seeds, base_seeds = _seeds(run), _seeds(baseline)
    for page_seed in sorted(base_seeds.keys() | seeds.keys()):
        got, want = seeds.get(page_seed, "absent"), base_seeds.get(page_seed, "absent")
        if got != want:
            out.append(f"{page_seed[0]} {page_seed[1]}: {got} (committed run: {want})")
    return out


def main(argv: list[str]) -> int:
    baseline: dict[str, Any] | None = None
    if argv[:1] == ["--baseline"]:
        baseline = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        argv = argv[2:]
    run = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    found = problems(run["summary"], full=baseline is not None)
    if baseline is not None:
        found += [f"differs from the committed run: {d}" for d in differences(run, baseline)]
    for p in found:
        print(f"EVAL GATE FAIL: {p}")
    print(f"eval gate: {len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

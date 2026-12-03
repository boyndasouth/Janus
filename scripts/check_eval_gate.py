"""Fail CI when an eval run breaks a hard rule (SPEC §11).

    python3 scripts/check_eval_gate.py /tmp/smoke.json

Gates: no honesty violations, no false verifies, every fixture expectation matched, and the
fix-verified rate over verifiable attempts at or above its target.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def problems(summary: dict[str, object]) -> list[str]:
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
    if num("expectation_match") < 1.0:
        out.append(f"expectation_match = {summary.get('expectation_match')} (< 1.0)")
    rate, target = num("fix_verified_rate_verifiable"), num("fix_verified_target")
    if rate < target:
        out.append(f"fix_verified_rate_verifiable = {rate} (< target {target})")
    return out


def main(path: str) -> int:
    summary = json.loads(Path(path).read_text(encoding="utf-8"))["summary"]
    found = problems(summary)
    for p in found:
        print(f"EVAL GATE FAIL: {p}")
    print(f"eval gate: {len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))

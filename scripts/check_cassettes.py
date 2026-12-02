"""Scan recorded LLM cassettes for secrets before committing them.

    docker compose run --rm --no-deps -v "${PWD}/scripts:/scripts:ro" api \
        uv run python /scripts/check_cassettes.py [DIR]

Checks every *.json under DIR (default: LLM_CASSETTE_DIR or /evals/cassettes):
- exactly the Recording fields (response text, usage, model ids, timestamp, request preview)
- no configured API key value appears anywhere (compared in memory, never printed)
- no key-like patterns (Google/Groq/OpenRouter/OpenAI keys, Bearer tokens, Authorization,
  api_key) and no long opaque tokens outside the sha256 `key` field
Exits 1 on any finding.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

EXPECTED_FIELDS = {
    "key",
    "agent",
    "family",
    "served_model",
    "provider",
    "content",
    "prompt_tokens",
    "completion_tokens",
    "recorded_at",
    "request_preview",
}
PATTERNS = {
    "google_api_key": re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    "groq_api_key": re.compile(r"gsk_[0-9A-Za-z]{20,}"),
    "openrouter_api_key": re.compile(r"sk-or-[0-9A-Za-z\-]{20,}"),
    "openai_style_key": re.compile(r"\bsk-[0-9A-Za-z_\-]{20,}"),
    "bearer_token": re.compile(r"bearer\s+[0-9A-Za-z._\-]{10,}", re.I),
    "authorization": re.compile(r"authorization", re.I),
    "api_key_word": re.compile(r"api[_-]?key", re.I),
    "long_opaque_token": re.compile(r"[0-9A-Za-z_\-]{40,}"),
}


def _secrets() -> dict[str, str]:
    return {
        name: value
        for name, value in os.environ.items()
        if value and len(value) >= 12 and (name.endswith("_API_KEY") or "SECRET" in name)
    }


def check_file(path: Path, secrets: dict[str, str]) -> list[str]:
    raw = path.read_text(encoding="utf-8")
    problems: list[str] = []
    for name, value in secrets.items():
        if value in raw:
            problems.append(f"contains the value of ${name}")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return [*problems, f"not valid JSON: {exc}"]
    if not isinstance(data, dict):
        return [*problems, "not a JSON object"]
    fields = set(data)
    if fields != EXPECTED_FIELDS:
        problems.append(
            f"unexpected fields: +{sorted(fields - EXPECTED_FIELDS)} -{sorted(EXPECTED_FIELDS - fields)}"
        )
    if not re.fullmatch(r"[0-9a-f]{64}", str(data.get("key", ""))):
        problems.append("key is not a sha256 hex digest")
    scanned = {k: v for k, v in data.items() if k != "key"}
    text = json.dumps(scanned)
    for label, pattern in PATTERNS.items():
        match = pattern.search(text)
        if match:
            problems.append(f"{label}: …{match.group(0)[:6]}… (redacted)")
    return problems


def main(argv: list[str]) -> int:
    default = os.environ.get("LLM_CASSETTE_DIR") or "/evals/cassettes"
    root = Path(argv[1] if len(argv) > 1 else default)
    files = sorted(root.rglob("*.json"))
    secrets = _secrets()
    bad = 0
    for path in files:
        problems = check_file(path, secrets)
        if problems:
            bad += 1
            print(f"FAIL {path.relative_to(root)}")
            for p in problems:
                print(f"     - {p}")
    agents = sorted({p.parent.name for p in files})
    print(
        f"{len(files)} cassette(s) in {root} ({', '.join(agents) or 'none'}); "
        f"{len(secrets)} configured secret value(s) compared; {bad} with findings."
    )
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

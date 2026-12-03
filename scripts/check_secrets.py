"""Look for committed secrets.

    python3 scripts/check_secrets.py              # every tracked file (CI)
    python3 scripts/check_secrets.py --history    # every added line in every commit (git log -p --all)
    python3 scripts/check_secrets.py --self-test  # planted fake keys must be found

Findings name the file (and commit, in --history mode), the line and the pattern, never
the matched value. A line that must contain a look-alike (a test fixture, a regex) can
opt out with the marker `secret-scan: allow`. Exits 1 on any finding.

Standard library only, so it runs on a bare CI runner.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

ALLOW_MARKER = "secret-scan: allow"

PATTERNS: dict[str, re.Pattern[str]] = {
    "google_api_key": re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),
    "groq_api_key": re.compile(r"\bgsk_[0-9A-Za-z]{30,}"),
    "openrouter_api_key": re.compile(r"\bsk-or-v1-[0-9a-f]{40,}"),
    "openai_style_key": re.compile(r"\bsk-(?:proj-|lf-)?[0-9A-Za-z_\-]{30,}"),
    "supabase_secret_key": re.compile(r"\bsb_secret_[0-9A-Za-z_\-]{20,}"),
    "jwt": re.compile(r"\beyJ[0-9A-Za-z_\-]{10,}\.eyJ[0-9A-Za-z_\-]{10,}\.[0-9A-Za-z_\-]{10,}"),
    "github_token": re.compile(r"\b(?:gh[pousr]_[0-9A-Za-z]{36,}|github_pat_[0-9A-Za-z_]{40,})"),
    "private_key": re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    "url_with_password": re.compile(
        r"\b(?:postgres(?:ql)?|redis|rediss|mysql)://[^\s:/@<>{}$\"']+:(?![<{$*])[^\s@<>{}\"']{6,}@"
    ),
    "duckdns_token": re.compile(
        r"duckdns\.org/update\?[^\s\"']*token=[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    ),
}

FORBIDDEN_NAMES = re.compile(
    r"(^|/)(\.env(\.[^/]+)?|id_rsa|id_ed25519|[^/]*\.pem|[^/]*\.p12|[^/]*\.key|duckdns\.token)$"
)
ALLOWED_NAMES = re.compile(r"(^|/)\.env\.(example|[a-z]+\.example)$")
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".woff", ".woff2", ".pdf"}


@dataclass(frozen=True)
class Finding:
    where: str
    line: int
    label: str
    commit: str = ""

    def __str__(self) -> str:
        prefix = f"{self.commit[:10]} " if self.commit else ""
        return f"{prefix}{self.where}:{self.line}: {self.label}"


def forbidden_name(path: str) -> bool:
    return bool(FORBIDDEN_NAMES.search(path)) and not ALLOWED_NAMES.search(path)


def scan_lines(where: str, lines: Iterable[tuple[int, str]], commit: str = "") -> Iterator[Finding]:
    for number, text in lines:
        if ALLOW_MARKER in text:
            continue
        for label, pattern in PATTERNS.items():
            if pattern.search(text):
                yield Finding(where, number, label, commit)


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True, encoding="utf-8", errors="replace"
    ).stdout


def scan_tracked() -> list[Finding]:
    findings: list[Finding] = []
    for path in _git("ls-files", "-z").split("\0"):
        if not path:
            continue
        if forbidden_name(path):
            findings.append(Finding(path, 0, "file must not be committed"))
            continue
        if PurePosixPath(path).suffix.lower() in SKIP_SUFFIXES:
            continue
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                findings.extend(scan_lines(path, enumerate(fh, start=1)))
        except (FileNotFoundError, IsADirectoryError):
            continue  # deleted in the working tree, or a submodule
    return findings


_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def scan_patch(patch: str) -> list[Finding]:
    """Added lines of a `git log -p` stream (commit headers, file headers, hunks)."""
    findings: list[Finding] = []
    commit = path = ""
    number = 0
    for raw in patch.splitlines():
        if raw.startswith("commit "):
            commit, path = raw.split()[1], ""
        elif raw.startswith("+++ "):
            target = raw[4:]
            path = target[2:] if target.startswith("b/") else ""
            if path and forbidden_name(path):
                findings.append(Finding(path, 0, "file must not be committed", commit))
        elif raw.startswith("@@"):
            match = _HUNK.match(raw)
            number = int(match.group(1)) if match else 0
        elif path and raw.startswith("+"):
            if PurePosixPath(path).suffix.lower() not in SKIP_SUFFIXES:
                findings.extend(scan_lines(path, [(number, raw[1:])], commit))
            number += 1
        elif path and raw.startswith(" "):
            number += 1
    return findings


def scan_history() -> list[Finding]:
    return scan_patch(_git("log", "-p", "--all", "--no-color", "--no-ext-diff", "--unified=0"))


def self_test() -> int:
    """Planted fake values (built at runtime so this file itself stays clean)."""
    fake = {
        "google_api_key": "AIza" + "x" * 35,
        "groq_api_key": "gsk_" + "A1" * 26,
        "openrouter_api_key": "sk-or-v1-" + "ab" * 32,
        "openai_style_key": "sk-lf-" + "c" * 36,
        "supabase_secret_key": "sb_secret_" + "Z" * 30,
        "jwt": "eyJ" + "a" * 20 + ".eyJ" + "b" * 20 + "." + "c" * 20,
        "github_token": "ghp_" + "d" * 36,
        "private_key": "-----BEGIN OPENSSH " + "PRIVATE KEY-----",
        "url_with_password": "postgresql://postgres.ref:" + "hunter2hunter2" + "@pooler.example:5432/postgres",
    }
    clean = [
        "DATABASE_URL=postgresql://postgres.<ref>:<password>@aws-0-region.pooler.supabase.com:5432/postgres",
        "REDIS_URL=redis://redis:6379/0",
        "LANGFUSE_PUBLIC_KEY=pk-lf-placeholder",
        'pattern = re.compile(r"AIza[0-9A-Za-z_\\-]{20,}")',
        "the key " + "AIza" + "y" * 35 + "  # " + ALLOW_MARKER,
    ]
    failures: list[str] = []
    for label, value in fake.items():
        got = {f.label for f in scan_lines("planted", [(1, f"VALUE={value}")])}
        if label not in got:
            failures.append(f"missed {label}")
    for text in clean:
        got = [f.label for f in scan_lines("clean", [(1, text)])]
        if got:
            failures.append(f"false positive {got} on a clean line")
    for name, bad in [(".env", True), ("apps/api/.env.prod", True), ("key.pem", True),
                      (".env.example", False), (".env.prod.example", False), ("app/env.ts", False)]:
        if forbidden_name(name) != bad:
            failures.append(f"file-name rule wrong for {name}")
    patch = (
        "commit 0123456789abcdef\n+++ b/config.txt\n@@ -0,0 +1,2 @@\n+ok\n+KEY=" + fake["groq_api_key"] + "\n"
        "commit fedcba9876543210\n+++ b/.env\n@@ -0,0 +1 @@\n+A=1\n"
    )
    history = scan_patch(patch)
    if not any(f.label == "groq_api_key" and f.line == 2 and f.commit.startswith("0123") for f in history):
        failures.append("history mode missed the planted key or its line number")
    if not any(f.where == ".env" for f in history):
        failures.append("history mode missed a committed .env")
    for f in failures:
        print(f"SELF-TEST FAIL: {f}")
    print(f"self-test: {len(fake)} planted values, {len(clean)} clean lines, {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--history", action="store_true", help="scan every commit's added lines")
    mode.add_argument("--self-test", action="store_true", help="check the patterns on planted values")
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()
    findings = scan_history() if args.history else scan_tracked()
    for finding in findings:
        print(f"FINDING {finding}")
    scope = "commits (all refs)" if args.history else "tracked files"
    print(f"secret scan over {scope}: {len(findings)} finding(s); values are never printed.")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

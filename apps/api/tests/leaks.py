"""What must never reach a public reader (SSE events, rows behind a share link)."""

from __future__ import annotations

import re

LEAKY_MESSAGE = (
    "Traceback (most recent call last):\n"
    '  File "/app/janus/tools/browser.py", line 42, in open_page\n'
    "ValueError: password=hunter2"
)
"""An exception message that would leak a traceback, a path, a class name and a secret."""

LEAK_PATTERNS = (
    r"Traceback",
    r'File "',
    r"\.py\b",
    r"/app/|/usr/|site-packages|[A-Za-z]:\\",
    r"\b[A-Z][A-Za-z]*(Error|Exception)\b",
    r"hunter2",
)


def leaks(text: str) -> list[str]:
    """The leak patterns found in `text`."""
    return [p for p in LEAK_PATTERNS if re.search(p, text)]

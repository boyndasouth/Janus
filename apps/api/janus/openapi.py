"""Export the API's OpenAPI schema (the frontend generates its TypeScript types from it).

    uv run python -m janus.openapi > openapi.json     # or: python -m janus.openapi openapi.json

A test fails when the committed apps/api/openapi.json differs from the app's schema.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from janus.core.config import Settings
from janus.main import create_app


def openapi_schema() -> dict[str, Any]:
    app = create_app(Settings(_env_file=None))  # pyright: ignore[reportCallIssue]
    return app.openapi()


def render() -> str:
    return json.dumps(openapi_schema(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    text = render()
    if argv:
        Path(argv[0]).write_text(text, encoding="utf-8", newline="\n")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

"""Recorded LLM responses, so tests and CI evals replay real model output at no cost.

The key is a sha256 over (agent, family, normalized messages, response schema). Normalization
removes what changes between runs but not between equivalent requests:
- registered replacements (the scan's origin becomes "<origin>", so a recording made against
  http://fixtures:8080 replays against a test server on an ephemeral port)
- UUIDs and ISO-8601 timestamps
- inline image data (screenshots); the prompt text still names each image's selector and src
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import BaseModel

CassetteMode = Literal["off", "replay", "record", "record_missing"]

_UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_TS_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})?\b")
_DATA_URL_RE = re.compile(r"data:image/[a-z+]+;base64,[A-Za-z0-9+/=]+")


class Recording(BaseModel):
    key: str
    agent: str
    family: str
    served_model: str
    provider: str
    content: str
    prompt_tokens: int
    completion_tokens: int
    recorded_at: datetime
    request_preview: str
    """Start of the last user message, to make cassette diffs reviewable."""


class Cassette:
    def __init__(
        self,
        directory: Path,
        mode: CassetteMode,
        *,
        replacements: dict[str, str] | None = None,
    ) -> None:
        self.directory = directory
        self.mode: CassetteMode = mode
        self._replacements = dict(replacements or {})

    @property
    def reads(self) -> bool:
        return self.mode in ("replay", "record_missing")

    @property
    def writes(self) -> bool:
        return self.mode in ("record", "record_missing")

    def add_replacement(self, value: str, placeholder: str) -> None:
        if value:
            self._replacements[value] = placeholder

    def mask(self, text: str) -> str:
        """Replace registered values (the scan origin) with their placeholders."""
        for value, placeholder in sorted(self._replacements.items(), key=lambda kv: -len(kv[0])):
            text = text.replace(value, placeholder)
        return text

    def unmask(self, text: str) -> str:
        """Inverse of mask(), for replayed responses (URLs point at the current origin)."""
        for value, placeholder in self._replacements.items():
            text = text.replace(placeholder, value)
        return text

    def normalize(self, text: str) -> str:
        for value, placeholder in sorted(self._replacements.items(), key=lambda kv: -len(kv[0])):
            text = text.replace(value, placeholder)
        text = _DATA_URL_RE.sub("<image>", text)
        text = _UUID_RE.sub("<uuid>", text)
        return _TS_RE.sub("<ts>", text)

    def key(
        self,
        *,
        agent: str,
        family: str,
        messages: list[dict[str, Any]],
        response_model: type[BaseModel],
    ) -> str:
        payload = {
            "agent": agent,
            "family": family,
            "messages": self.normalize(json.dumps(messages, sort_keys=True)),
            "schema": response_model.model_json_schema(),
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def path(self, agent: str, key: str) -> Path:
        return self.directory / agent / f"{key[:16]}.json"

    def load(self, agent: str, key: str) -> Recording | None:
        file = self.path(agent, key)
        if not file.is_file():
            return None
        recording = Recording.model_validate_json(file.read_text(encoding="utf-8"))
        if recording.key != key:
            return None
        return recording.model_copy(update={"content": self.unmask(recording.content)})

    def save(
        self,
        *,
        agent: str,
        key: str,
        family: str,
        served_model: str,
        provider: str,
        content: str,
        prompt_tokens: int,
        completion_tokens: int,
        messages: list[dict[str, Any]],
    ) -> Path:
        recording = Recording(
            key=key,
            agent=agent,
            family=family,
            served_model=served_model,
            provider=provider,
            content=self.mask(content),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            recorded_at=datetime.now(UTC),
            request_preview=_preview(messages, self.normalize),
        )
        file = self.path(agent, key)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(recording.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return file


def _preview(messages: list[dict[str, Any]], normalize: Callable[[str], str]) -> str:
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        content: object = message.get("content")
        if isinstance(content, list):
            texts: list[str] = []
            for part in cast(list[object], content):
                if isinstance(part, dict):
                    texts.append(str(cast(dict[str, object], part).get("text", "")))
            content = " ".join(texts)
        return normalize(str(content))[:300]
    return ""

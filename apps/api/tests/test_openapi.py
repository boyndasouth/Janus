"""The committed OpenAPI schema matches the app, and every API route documents the error shape."""

from __future__ import annotations

import json
from pathlib import Path

from janus.core.events import EVENT_TYPES
from janus.models.events import FRAMES, PAYLOADS
from janus.openapi import openapi_schema, render

SCHEMA_FILE = Path(__file__).resolve().parent.parent / "openapi.json"


def test_committed_schema_is_current() -> None:
    assert SCHEMA_FILE.exists(), "run: uv run python -m janus.openapi openapi.json"
    assert json.loads(SCHEMA_FILE.read_text(encoding="utf-8")) == json.loads(render()), (
        "apps/api/openapi.json is stale: run `uv run python -m janus.openapi openapi.json` "
        "in the api container and commit it (the frontend's types come from it)"
    )


def test_api_routes_document_the_error_shape() -> None:
    schema = openapi_schema()
    assert "ErrorBody" in schema["components"]["schemas"]
    for path, methods in schema["paths"].items():
        if not path.startswith("/api/"):
            continue
        for method, op in methods.items():
            errors = [code for code in op["responses"] if code.startswith(("4", "5"))]
            assert errors, f"{method.upper()} {path} documents no error responses"
            for code in errors:
                content = op["responses"][code]["content"]["application/json"]["schema"]
                assert content == {"$ref": "#/components/schemas/ErrorBody"}, (method, path, code)


def test_frontend_types_are_exported() -> None:
    schemas = openapi_schema()["components"]["schemas"]
    expected = {
        "ScanCreate", "ScanCreated", "ScanSummary", "ScanPage", "QueueStatus", "IssuesResponse",
        "ClusterOut", "ProposalOut", "VerificationOut", "ReportResponse", "Report",
        "Health",
    }  # fmt: skip
    assert expected <= set(schemas)
    paths = openapi_schema()["paths"]
    content = paths["/api/scans/{scan_id}/events"]["get"]["responses"]["200"]["content"]
    assert "text/event-stream" in content
    # every event type has a frame schema, and the union is discriminated by `type`
    union = content["application/json"]["schema"]
    assert union["discriminator"]["propertyName"] == "type"
    assert set(union["discriminator"]["mapping"]) == set(EVENT_TYPES)
    for ref in union["discriminator"]["mapping"].values():
        assert ref.rsplit("/", 1)[1] in schemas


def test_every_event_type_has_a_payload_schema() -> None:
    assert set(PAYLOADS) == EVENT_TYPES
    assert len({f.__name__ for f in FRAMES}) == len(PAYLOADS)  # no two frames share a name

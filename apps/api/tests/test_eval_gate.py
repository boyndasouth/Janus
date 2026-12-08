"""scripts/check_eval_gate.py: the smoke gate and the nightly comparison with the committed run.
The script sits outside the package; the test is skipped where it isn't mounted (run the
container with `-v ./scripts:/scripts:ro`)."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_CANDIDATES = [
    *(p / "scripts" / "check_eval_gate.py" for p in Path(__file__).resolve().parents),
    Path("/scripts/check_eval_gate.py"),
]
_SCRIPT = next((p for p in _CANDIDATES if p.exists()), None)
pytestmark = pytest.mark.skipif(_SCRIPT is None, reason="scripts/ is not mounted")


@pytest.fixture(scope="module")
def gate() -> ModuleType:
    assert _SCRIPT is not None
    spec = importlib.util.spec_from_file_location("check_eval_gate", _SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(**summary: Any) -> dict[str, Any]:
    base = {
        "honesty_violations": 0,
        "false_verify_rate": 0.0,
        "expectation_match": 0.964,
        "fix_verified_rate_verifiable": 0.727,
        "fix_verified_target": 0.7,
        "requests": 143,
        "tokens": 1000,
        "median_page_seconds": 7.1,
    }
    seeds = [{"seed": "f01-a", "outcome": "verified"}, {"seed": "f01-b", "outcome": "needs_human"}]
    return {"summary": base | summary, "pages": [{"page": "01.html", "seeds": seeds}]}


def test_smoke_gate_requires_every_expectation(gate: Any) -> None:
    assert gate.problems(run()["summary"]) == ["expectation_match = 0.964 (< 1.0)"]
    assert gate.problems(run(expectation_match=1.0)["summary"]) == []


def test_a_run_without_ai_fails(gate: Any) -> None:
    found = gate.problems(run(requests=0, expectation_match=1.0)["summary"])
    assert found and "without AI" in found[0]


def test_full_replay_must_reproduce_the_committed_run(gate: Any) -> None:
    baseline = run()
    assert gate.problems(baseline["summary"], full=True) == []  # known misses are fine
    same = run(median_page_seconds=3.2)  # timings differ in a replay: ignored
    assert gate.differences(same, baseline) == []

    changed = copy.deepcopy(baseline)
    changed["summary"]["tokens"] = 999
    changed["pages"][0]["seeds"][1]["outcome"] = "verified"
    assert gate.differences(changed, baseline) == [
        "tokens: 999 (committed run: 1000)",
        "01.html f01-b: verified (committed run: needs_human)",
    ]


def test_main_with_baseline(gate: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base, new = tmp_path / "base.json", tmp_path / "new.json"
    base.write_text(json.dumps(run()), encoding="utf-8")
    new.write_text(json.dumps(run(median_page_seconds=1.0)), encoding="utf-8")
    assert gate.main(["--baseline", str(base), str(new)]) == 0
    new.write_text(json.dumps(run(requests=142)), encoding="utf-8")
    assert gate.main(["--baseline", str(base), str(new)]) == 1
    assert "requests: 142 (committed run: 143)" in capsys.readouterr().out

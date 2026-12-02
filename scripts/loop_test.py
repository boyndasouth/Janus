"""Before Milestone 3: does a CrewAI Flow router loop back to an earlier step? (no LLM)

The SPEC §6 shape: triage -> author_fixes (listens to triage OR "retry") -> @router verify ->
"retry" | "report". Issue a passes on attempt 1, b on attempt 2, c never (needs_human after
1 attempt + 2 retries). Run inside the api image:

    docker compose run --rm --no-deps -v "${PWD}/scripts:/scripts:ro" api \
        uv run python /scripts/loop_test.py

Exit 0 and "LOOP OK" means the router-loop design works on the installed CrewAI version.
"""

from __future__ import annotations

import asyncio
import os

os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")

import crewai  # noqa: E402
from crewai.flow.flow import Flow, listen, or_, router, start  # noqa: E402
from pydantic import BaseModel  # noqa: E402

MAX_RETRIES = 2


class S(BaseModel):
    issues: list[str] = []
    attempts: dict[str, int] = {}
    status: dict[str, str] = {}
    trace: list[str] = []
    reports: int = 0


# how many attempts until verified (None = never)
PASS_ON: dict[str, int | None] = {"a": 1, "b": 2, "c": None}


class Toy(Flow[S]):
    @start()
    async def triage(self) -> None:
        self.state.issues = list(PASS_ON)
        self.state.trace.append("triage")

    @listen(or_(triage, "retry"))
    async def author_fixes(self) -> None:
        pending = [i for i in self.state.issues if self.state.status.get(i) in (None, "rejected")]
        for i in pending:
            self.state.attempts[i] = self.state.attempts.get(i, 0) + 1
        self.state.trace.append(f"author{sorted(pending)}")
        await asyncio.sleep(0)

    @router(author_fixes)
    async def verify(self) -> str:
        for i, n in self.state.attempts.items():
            if self.state.status.get(i) in ("verified", "needs_human"):
                continue
            target = PASS_ON[i]
            if target is not None and n >= target:
                self.state.status[i] = "verified"
            elif n > MAX_RETRIES:  # 1 first attempt + 2 retries
                self.state.status[i] = "needs_human"
            else:
                self.state.status[i] = "rejected"
        retry = any(s == "rejected" for s in self.state.status.values())
        self.state.trace.append(f"verify->{'retry' if retry else 'report'}")
        return "retry" if retry else "report"

    @listen("report")
    async def write_report(self) -> None:
        self.state.reports += 1
        self.state.trace.append("report")


async def main() -> None:
    print("crewai", crewai.__version__)
    flow = Toy(suppress_flow_events=True)
    await flow.kickoff_async()  # pyright: ignore[reportUnknownMemberType]
    s = flow.state
    print("trace   :", " | ".join(s.trace))
    print("attempts:", s.attempts)
    print("status  :", s.status)
    print("reports :", s.reports)
    assert s.status == {"a": "verified", "b": "verified", "c": "needs_human"}, s.status
    assert s.attempts == {"a": 1, "b": 2, "c": 3}, s.attempts
    assert s.reports == 1
    assert s.trace.count("triage") == 1
    # a fresh instance must loop the same way (no module-level state)
    again = Toy(suppress_flow_events=True)
    await again.kickoff_async()  # pyright: ignore[reportUnknownMemberType]
    assert again.state.trace == s.trace
    print("LOOP OK: router loop re-ran author_fixes/verify 3 times, report fired once")


if __name__ == "__main__":
    asyncio.run(main())

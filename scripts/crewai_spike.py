"""Milestone 2 spike: confirm CrewAI 1.15 / LiteLLM 1.105 APIs against the installed source.

No network, no API keys. A scripted BaseLLM subclass stands in for the model, and LiteLLM's
`mock_response` stands in for providers. Run inside the api image:

    docker compose run --rm --no-deps -v "${PWD}/scripts:/scripts:ro" api \
        uv run python /scripts/crewai_spike.py

Each check prints PASS/FAIL/INFO lines; the findings go into docs/DECISIONS.md.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")

from crewai import Agent, Crew, Task  # noqa: E402
from crewai.flow.flow import Flow, listen, start  # noqa: E402
from crewai.llms.base_llm import BaseLLM  # noqa: E402
from pydantic import BaseModel, PrivateAttr  # noqa: E402

RESULTS: list[tuple[str, str, str]] = []


def report(check: str, status: str, detail: str) -> None:
    RESULTS.append((check, status, detail))
    print(f"[{status}] {check}: {detail}", flush=True)


class Verdict(BaseModel):
    label: str
    score: int


class ScriptedLLM(BaseLLM):
    """Returns queued responses; records how CrewAI invokes it."""

    _queue: list[str] = PrivateAttr(default_factory=list[str])
    _log: list[dict[str, Any]] = PrivateAttr(default_factory=list[dict[str, Any]])
    _delay: float = PrivateAttr(default=0.0)

    def script(self, *responses: str, delay: float = 0.0) -> ScriptedLLM:
        self._queue = list(responses)
        self._delay = delay
        return self

    def _next(self, method: str, messages: Any, **kw: Any) -> str:
        self._log.append(
            {
                "method": method,
                "messages": messages,
                "response_model": kw.get("response_model"),
                "tools": kw.get("tools"),
            }
        )
        return self._queue.pop(0) if self._queue else '{"label": "fallback", "score": 0}'

    def call(
        self,
        messages: Any,
        tools: Any = None,
        callbacks: Any = None,
        available_functions: Any = None,
        from_task: Any = None,
        from_agent: Any = None,
        response_model: Any = None,
    ) -> str:
        time.sleep(self._delay)
        return self._next("call", messages, response_model=response_model, tools=tools)

    async def acall(
        self,
        messages: Any,
        tools: Any = None,
        callbacks: Any = None,
        available_functions: Any = None,
        from_task: Any = None,
        from_agent: Any = None,
        response_model: Any = None,
    ) -> str:
        await asyncio.sleep(self._delay)
        return self._next("acall", messages, response_model=response_model, tools=tools)

    def supports_function_calling(self) -> bool:
        return False


def make_crew(llm: BaseLLM, *, guardrail: Any = None) -> Crew:
    agent = Agent(
        role="Judge",
        goal="Label things",
        backstory="Terse.",
        llm=llm,
        allow_delegation=False,
        verbose=False,
    )
    task_kw: dict[str, Any] = {}
    if guardrail is not None:
        task_kw = {"guardrail": guardrail, "guardrail_max_retries": 1}
    task = Task(
        description="Judge {thing}.",
        expected_output="A Verdict.",
        agent=agent,
        output_pydantic=Verdict,
        **task_kw,
    )
    return Crew(agents=[agent], tasks=[task], verbose=False)


async def check_crew_akickoff() -> None:
    llm = ScriptedLLM(model="scripted/judge").script('{"label": "ok", "score": 3}')
    out = await make_crew(llm).akickoff(inputs={"thing": "a kayak"})
    methods = [e["method"] for e in llm._log]
    report("crew.akickoff -> BaseLLM method", "INFO", f"methods={methods} calls={len(methods)}")
    report(
        "output_pydantic",
        "PASS" if isinstance(out.pydantic, Verdict) else "FAIL",
        f"pydantic={out.pydantic!r}",
    )
    rm = llm._log[0]["response_model"]
    report("response_model passed to LLM", "INFO", f"{getattr(rm, '__name__', rm)}")
    first = llm._log[0]["messages"]
    shape = (
        type(first).__name__
        if not isinstance(first, list)
        else [(m.get("role"), type(m.get("content")).__name__) for m in first]
    )
    report("message shape", "INFO", f"{shape}")
    interp = "a kayak" in str(first)
    report("inputs interpolation", "PASS" if interp else "FAIL", f"found={interp}")
    report("crew.usage_metrics", "INFO", f"{getattr(out, 'token_usage', None)}")


async def check_guardrail_retry() -> None:
    # No return annotation: CrewAI rejects a string (postponed) annotation here.
    def guard(output: Any):  # type: ignore[no-untyped-def]  # noqa: ANN202
        v = output.pydantic
        if v is None or v.score < 1:
            return False, "score must be >= 1 (validation error injected by spike)"
        return True, output

    llm = ScriptedLLM(model="scripted/judge").script(
        '{"label": "bad", "score": 0}', '{"label": "good", "score": 2}'
    )
    out = await make_crew(llm, guardrail=guard).akickoff(inputs={"thing": "x"})
    second = str(llm._log[1]["messages"]) if len(llm._log) > 1 else ""
    report(
        "guardrail retry once",
        "PASS" if out.pydantic and out.pydantic.score == 2 else "FAIL",
        f"calls={len(llm._log)} final={out.pydantic!r}",
    )
    report(
        "guardrail error fed back",
        "PASS" if "score must be >= 1" in second else "FAIL",
        f"error text in retry prompt={'score must be >= 1' in second}",
    )

    llm2 = ScriptedLLM(model="scripted/judge").script(
        '{"label": "bad", "score": 0}', '{"label": "bad", "score": 0}'
    )
    try:
        await make_crew(llm2, guardrail=guard).akickoff(inputs={"thing": "x"})
        report("guardrail exhausted", "FAIL", "no exception")
    except Exception as exc:  # noqa: BLE001
        report("guardrail exhausted", "PASS", f"{type(exc).__name__} after {len(llm2._log)} calls")


async def check_bad_json() -> None:
    llm = ScriptedLLM(model="scripted/judge").script("not json at all", "still not json")
    try:
        out = await make_crew(llm).akickoff(inputs={"thing": "x"})
        report(
            "unparseable output",
            "INFO",
            f"pydantic={out.pydantic!r} raw={out.raw[:40]!r} calls={len(llm._log)}",
        )
    except Exception as exc:  # noqa: BLE001
        report("unparseable output", "INFO", f"raises {type(exc).__name__}: {str(exc)[:120]}")


async def check_agent_kickoff() -> None:
    llm = ScriptedLLM(model="scripted/judge").script('{"label": "solo", "score": 1}')
    agent = Agent(role="Judge", goal="Label", backstory="Terse.", llm=llm, verbose=False)
    out = await agent.kickoff_async("Judge a kayak.", response_format=Verdict)
    report(
        "agent.kickoff_async(response_format)",
        "PASS" if isinstance(out.pydantic, Verdict) else "FAIL",
        f"pydantic={out.pydantic!r} methods={[e['method'] for e in llm._log]}",
    )


class _RateLimit(Exception):
    status_code = 429


async def check_rate_limit_wrapper() -> None:
    class Throttled(ScriptedLLM):
        _attempts: int = PrivateAttr(default=0)
        _outside: bool = PrivateAttr(default=False)

        async def acall(
            self,
            messages: Any,
            tools: Any = None,
            callbacks: Any = None,
            available_functions: Any = None,
            from_task: Any = None,
            from_agent: Any = None,
            response_model: Any = None,
        ) -> str:
            self._attempts += 1
            failure: BaseException | None = None
            try:
                raise _RateLimit("429 rate limit")
            except _RateLimit as exc:
                if not self._outside:
                    raise RuntimeError("all providers failed") from exc
                failure = exc
            raise RuntimeError(f"all providers failed ({type(failure).__name__})")

    for outside in (False, True):
        llm = Throttled(model="scripted/judge")
        llm._outside = outside
        t0 = time.monotonic()
        try:
            await llm.acall("hi")
        except RuntimeError:
            pass
        label = "raised outside except" if outside else "raised from 429"
        report(
            f"CrewAI rate-limit wrapper ({label})",
            "INFO",
            f"attempts={llm._attempts} elapsed={time.monotonic() - t0:.1f}s",
        )


class FlowState(BaseModel):
    steps: list[str] = []
    overlap_s: float = 0.0


class SpikeFlow(Flow[FlowState]):
    @start()
    async def first(self) -> None:
        self.state.steps.append("first")

    @listen(first)
    async def second(self) -> None:
        llms = [
            ScriptedLLM(model="scripted/judge").script('{"label":"p","score":1}', delay=0.5)
            for _ in range(3)
        ]
        t0 = time.monotonic()
        await asyncio.gather(*(make_crew(llm).akickoff(inputs={"thing": "p"}) for llm in llms))
        self.state.overlap_s = time.monotonic() - t0
        self.state.steps.append("second")


async def check_flow() -> None:
    flow = SpikeFlow()
    await flow.kickoff_async()
    st = flow.state
    report(
        "Flow[State] async start/listen",
        "PASS" if st.steps == ["first", "second"] else "FAIL",
        f"steps={st.steps} state_id={getattr(st, 'id', None)!r}",
    )
    report(
        "3 crews gathered in a flow step",
        "PASS" if st.overlap_s < 1.2 else "FAIL",
        f"elapsed={st.overlap_s:.2f}s for 3x0.5s LLM calls (<1.2s means concurrent)",
    )


async def check_litellm_router() -> None:
    import litellm
    from litellm import Router
    from litellm.router import RetryPolicy

    report("RetryPolicy fields", "INFO", f"{sorted(RetryPolicy.model_fields)}")
    ok = {"choices": None}
    router = Router(
        model_list=[
            {
                "model_name": "primary",
                "litellm_params": {
                    "model": "gemini/spike-primary",
                    "mock_response": "litellm.RateLimitError",
                },
            },
            {
                "model_name": "fallback",
                "litellm_params": {
                    "model": "groq/spike-fallback",
                    "mock_response": '{"label":"fb","score":1}',
                },
            },
        ],
        fallbacks=[{"primary": ["fallback"]}],
        retry_policy=RetryPolicy(RateLimitErrorRetries=1, DefaultRetries=0),
        num_retries=1,
    )
    t0 = time.monotonic()
    resp: Any = await router.acompletion(
        model="primary",
        messages=[{"role": "user", "content": "hi"}],
        metadata={"scan_id": "spike", "agent": "judge"},
    )
    served = getattr(resp, "model", None)
    hidden = getattr(resp, "_hidden_params", {}) or {}
    ok["choices"] = resp.choices[0].message.content
    report(
        "router 429 -> fallback",
        "PASS" if ok["choices"] and "fb" in ok["choices"] else "FAIL",
        f"content={ok['choices']!r} resp.model={served!r} "
        f"hidden.model_group={hidden.get('model_group')!r} "
        f"hidden.api_base/custom_llm_provider={hidden.get('custom_llm_provider')!r} "
        f"elapsed={time.monotonic() - t0:.1f}s",
    )
    report("usage on mock response", "INFO", f"{getattr(resp, 'usage', None)}")
    try:
        cost = litellm.completion_cost(completion_response=resp)
        report("completion_cost on unknown model", "INFO", f"{cost}")
    except Exception as exc:  # noqa: BLE001
        report("completion_cost on unknown model", "INFO", f"raises {type(exc).__name__}")

    dead = Router(
        model_list=[
            {
                "model_name": "primary",
                "litellm_params": {
                    "model": "gemini/spike-primary",
                    "mock_response": "litellm.RateLimitError",
                },
            }
        ],
        num_retries=0,
    )
    try:
        await dead.acompletion(model="primary", messages=[{"role": "user", "content": "hi"}])
        report("router all-fail", "FAIL", "no exception")
    except Exception as exc:  # noqa: BLE001
        report("router all-fail", "PASS", f"raises {type(exc).__module__}.{type(exc).__name__}")
    report(
        "supports_vision(gemini/gemini-2.5-flash)",
        "INFO",
        f"{litellm.supports_vision(model='gemini/gemini-2.5-flash')}",
    )


def check_multimodal_and_telemetry() -> None:
    try:
        import crewai_files  # type: ignore[import-not-found]  # noqa: F401

        has_files = True
    except ImportError:
        has_files = False
    report("crewai_files installed (Task.input_files)", "INFO", f"{has_files}")
    import crewai_core.telemetry as tel

    src = open(tel.__file__, encoding="utf-8").read()
    names = sorted(
        {
            w
            for w in src.replace('"', " ").replace("'", " ").split()
            if w.isupper() and w.startswith(("CREWAI_DISABLE", "OTEL_SDK"))
        }
    )
    report("telemetry env names in source", "INFO", f"{names}")


async def main() -> None:
    for check in (
        check_crew_akickoff,
        check_guardrail_retry,
        check_bad_json,
        check_agent_kickoff,
        check_rate_limit_wrapper,
        check_flow,
        check_litellm_router,
    ):
        try:
            await check()
        except Exception as exc:  # noqa: BLE001
            report(check.__name__, "ERROR", f"{type(exc).__name__}: {str(exc)[:600]}")
    check_multimodal_and_telemetry()
    fails = [r for r in RESULTS if r[1] in {"FAIL", "ERROR"}]
    print(f"\n{len(RESULTS)} results, {len(fails)} FAIL/ERROR")


if __name__ == "__main__":
    asyncio.run(main())

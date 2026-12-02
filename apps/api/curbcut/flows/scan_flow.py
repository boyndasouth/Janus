"""ScanFlow (SPEC §6) through triage: plan -> detect -> cluster -> triage.

Detection is deterministic and always runs. Agents add judgment when an LLM is usable; when it
isn't (no model configured, all providers failing, budget exhausted), each step falls back to
its deterministic answer and the state records why (SPEC §10 graceful degradation).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from crewai.flow.flow import Flow, listen, start
from playwright.async_api import Browser
from playwright.async_api import Error as PlaywrightError
from pydantic import PrivateAttr

from curbcut.agents.clustering import baseline_clusters, finalize_clusters, finalize_triage
from curbcut.agents.crews import Agents
from curbcut.agents.evidence import (
    dismissed_ids,
    from_aria,
    from_axe,
    from_judgments,
    from_keyboard,
    from_vision,
)
from curbcut.core.config import Settings
from curbcut.core.ssrf import Resolver, UrlRejectedError, system_resolver
from curbcut.llm.client import EmitFn
from curbcut.llm.errors import (
    BudgetExceededError,
    CassetteMissError,
    LLMError,
    LLMUnavailableError,
    OutputValidationError,
    QuotaExhaustedError,
)
from curbcut.llm.ledger import TokenLedger
from curbcut.models.agents import CrawlPlan, PageTarget, SpecialistReview, TriageDraft, VisionReview
from curbcut.models.aria import AriaSnapshotResult
from curbcut.models.axe import AxeResult
from curbcut.models.evidence import EvidenceItem
from curbcut.models.keyboard import KeyboardWalkResult
from curbcut.models.scan import PageResult, ScanState
from curbcut.models.vision import ImageCapture
from curbcut.tools.aria import aria_snapshot
from curbcut.tools.axe import run_axe
from curbcut.tools.browser import open_page
from curbcut.tools.crawl import crawl
from curbcut.tools.keyboard import keyboard_walk
from curbcut.tools.vision import capture_images

_TOOL_ERRORS: tuple[type[Exception], ...] = (
    UrlRejectedError,
    PlaywrightError,
    httpx.HTTPError,
    TimeoutError,
)


@dataclass
class ScanDeps:
    settings: Settings
    browser: Browser
    ledger: TokenLedger
    emit: EmitFn
    agents: Agents | None = None
    """None when no LLM is configured: deterministic results only."""
    resolver: Resolver = system_resolver


@dataclass
class _Collected:
    axe: AxeResult | None = None
    aria: AriaSnapshotResult | None = None
    keyboard: KeyboardWalkResult | None = None
    images: ImageCapture | None = None


class ScanFlow(Flow[ScanState]):
    _deps: ScanDeps | None = PrivateAttr(default=None)

    def bind(self, deps: ScanDeps) -> ScanFlow:
        self._deps = deps
        return self

    @property
    def deps(self) -> ScanDeps:
        if self._deps is None:
            raise RuntimeError("ScanFlow.bind(deps) must be called before kickoff")
        return self._deps

    # ---- helpers -----------------------------------------------------------------------

    async def _event(self, type: str, agent: str, payload: dict[str, Any] | None = None) -> None:
        await self.deps.emit(self.state.scan_id, type, agent, payload)

    def _llm_usable(self) -> bool:
        return (
            self.deps.agents is not None
            and not self.state.ai_unavailable
            and self.state.partial_reason is None
        )

    async def _on_llm_error(self, exc: LLMError, agent: str) -> None:
        """Record why an agent produced nothing; switch the scan to deterministic if needed."""
        if isinstance(exc, CassetteMissError):
            raise exc  # replay mode: a missing recording is a test failure, not a degradation
        if isinstance(exc, QuotaExhaustedError):
            self.state.quota_exhausted.update(exc.exhausted)
        if isinstance(exc, LLMUnavailableError):
            if not self.state.ai_unavailable:
                self.state.ai_unavailable = True
                self.state.ai_unavailable_reason = exc.reason
                await self._event("ai.unavailable", "flow", {"reason": exc.reason})
        elif isinstance(exc, BudgetExceededError):
            if self.state.partial_reason is None:
                self.state.partial_reason = str(exc)
                await self._event(
                    "budget.exceeded",
                    "flow",
                    {"kind": exc.kind, "used": exc.used, "limit": exc.limit},
                )
        elif isinstance(exc, OutputValidationError):
            self.state.agent_failures.append(f"{agent}: {exc.error.splitlines()[0][:200]}")
        else:
            self.state.agent_failures.append(f"{agent}: {exc}")

    async def _step[T](self, name: str, body: Callable[[], Awaitable[T]]) -> T:
        started = time.monotonic()
        await self._event("step.started", "flow", {"step": name})
        result = await body()
        self._sync_usage()
        await self._event(
            "step.finished",
            "flow",
            {"step": name, "seconds": round(time.monotonic() - started, 2)},
        )
        return result

    def _sync_usage(self) -> None:
        snapshot = self.deps.ledger.snapshot()
        self.state.usage = snapshot
        self.state.tokens_used = snapshot.total.total_tokens
        if self.deps.agents is not None:
            self.state.providers_exhausted = self.deps.agents.llm.exhausted_providers()

    async def _tool[T](
        self, page: PageResult, agent: str, tool: str, body: Callable[[], Awaitable[T]]
    ) -> T | None:
        await self._event("tool.started", agent, {"tool": tool, "page": page.url})
        try:
            result = await body()
        except _TOOL_ERRORS as exc:
            message = f"{type(exc).__name__}: {str(exc).splitlines()[0][:200] if str(exc) else ''}"
            page.tool_errors[tool] = message
            await self._event(
                "tool.failed", agent, {"tool": tool, "page": page.url, "error": message}
            )
            return None
        await self._event(
            "tool.finished", agent, {"tool": tool, "page": page.url} | _counts(result)
        )
        return result

    # ---- steps -------------------------------------------------------------------------

    @start()
    async def plan(self) -> None:
        await self._step("plan", self._plan)

    async def _plan(self) -> None:
        deps = self.deps
        await self._event("tool.started", "crawl_planner", {"tool": "crawl"})
        result = await crawl(
            self.state.start_url,
            page_budget=self.state.page_budget,
            browser=deps.browser,
            settings=deps.settings,
            resolver=deps.resolver,
        )
        self.state.crawl = result
        await self._event(
            "tool.finished",
            "crawl_planner",
            {
                "tool": "crawl",
                "candidates": len(result.candidates),
                "skipped": len(result.skipped),
                "robots": result.robots.status,
            },
        )
        fallback = CrawlPlan.model_construct(
            pages=[
                PageTarget(
                    url=c.url,
                    reason="deterministic: one page per URL pattern",
                    template_guess=c.pattern,
                )
                for c in result.selected
            ]
        )
        plan = fallback
        origin: Literal["crawl_planner", "deterministic"] = "deterministic"
        agents = deps.agents
        if (
            agents is not None
            and result.selected
            and len(result.candidates) > 1
            and self._llm_usable()
        ):
            try:
                plan, origin = await agents.plan_crawl(result), "crawl_planner"
            except LLMError as exc:
                await self._on_llm_error(exc, "crawl_planner")
        self.state.crawl_plan = plan
        self.state.plan_origin = origin
        self.state.pages = [
            PageResult(page_index=n, url=p.url, template_guess=p.template_guess)
            for n, p in enumerate(plan.pages[: self.state.page_budget])
        ]
        await self._event(
            "crawl.planned",
            "crawl_planner",
            {"origin": origin, "pages": [p.url for p in self.state.pages]},
        )

    @listen(plan)
    async def detect(self) -> None:
        await self._step("detect", self._detect)

    async def _detect(self) -> None:
        settings = self.deps.settings
        semaphore = asyncio.Semaphore(max(1, settings.max_concurrent_pages))

        async def one(page: PageResult) -> None:
            async with semaphore:
                if self.deps.ledger.elapsed_s >= settings.max_scan_seconds:
                    self.state.skipped_pages.append(page.url)
                    await self._not_audited(page, "scan time budget exceeded before this page")
                    if self.state.partial_reason is None:
                        self.state.partial_reason = "scan time budget exceeded"
                        await self._event("budget.exceeded", "flow", {"kind": "time"})
                    return
                await self._detect_page(page)

        await asyncio.gather(*(one(p) for p in self.state.pages))

    async def _collect(self, page: PageResult) -> _Collected:
        deps = self.deps
        out = _Collected()
        loaded: list[str] = []
        """Collectors whose browser context loaded the page."""
        limit = asyncio.Semaphore(max(1, deps.settings.page_collection_parallelism))

        def opened() -> Any:
            return open_page(
                page.url, browser=deps.browser, settings=deps.settings, resolver=deps.resolver
            )

        async def axe_and_aria() -> None:
            async with limit:
                try:
                    async with opened() as session:
                        loaded.append("ok")
                        out.axe = await self._tool(
                            page,
                            "auditor",
                            "run_axe",
                            lambda: run_axe(session.page, settings=deps.settings),
                        )
                        out.aria = await self._tool(
                            page,
                            "screen_reader_simulator",
                            "aria_snapshot",
                            lambda: aria_snapshot(session.page, settings=deps.settings),
                        )
                except _TOOL_ERRORS as exc:
                    await self._page_failed(page, "open_page:axe", exc)

        async def keyboard() -> None:
            async with limit:
                try:
                    async with opened() as session:
                        loaded.append("ok")
                        out.keyboard = await self._tool(
                            page,
                            "keyboard_navigator",
                            "keyboard_walk",
                            lambda: keyboard_walk(session.page, settings=deps.settings),
                        )
                except _TOOL_ERRORS as exc:
                    await self._page_failed(page, "open_page:keyboard", exc)

        async def images() -> None:
            async with limit:
                try:
                    async with opened() as session:
                        loaded.append("ok")
                        out.images = await self._tool(
                            page,
                            "vision_inspector",
                            "capture_images",
                            lambda: capture_images(session.page, settings=deps.settings),
                        )
                except _TOOL_ERRORS as exc:
                    await self._page_failed(page, "open_page:images", exc)

        await asyncio.gather(axe_and_aria(), keyboard(), images())
        if not loaded:
            errors = [v for k, v in sorted(page.tool_errors.items()) if k.startswith("open_page:")]
            await self._not_audited(
                page, f"page could not be loaded: {errors[0] if errors else 'unknown error'}"
            )
        return out

    async def _not_audited(self, page: PageResult, reason: str) -> None:
        page.status = "not_audited"
        page.not_audited_reason = reason
        await self._event("page.not_audited", "flow", {"page": page.url, "reason": reason})

    async def _page_failed(self, page: PageResult, what: str, exc: Exception) -> None:
        message = f"{type(exc).__name__}: {str(exc).splitlines()[0][:200] if str(exc) else ''}"
        page.tool_errors[what] = message
        await self._event("tool.failed", "flow", {"tool": what, "page": page.url, "error": message})

    async def _detect_page(self, page: PageResult) -> None:
        got = await self._collect(page)
        if page.status == "not_audited":
            return
        n = page.page_index
        kb_items = from_keyboard(n, got.keyboard) if got.keyboard else []
        aria_items = from_aria(n, got.aria) if got.aria else []
        axe_items = from_axe(n, got.axe) if got.axe else []
        if got.images:
            page.images_found = len(got.images.images)

        extra: list[EvidenceItem] = []
        findings: list[Any] = []
        agents = self.deps.agents
        if agents is not None and self._llm_usable():
            jobs: dict[str, Awaitable[Any]] = {}
            if got.keyboard:
                jobs["keyboard_navigator"] = agents.review_keyboard(
                    page.url, kb_items, got.keyboard
                )
            if got.aria:
                jobs["screen_reader_simulator"] = agents.review_screen_reader(
                    page.url, aria_items, got.aria, got.keyboard
                )
            if got.images and got.images.captured:
                jobs["vision_inspector"] = agents.inspect_images(page.url, got.images)
            results = await asyncio.gather(*jobs.values(), return_exceptions=True)
            for name, result in zip(jobs, results, strict=True):
                if isinstance(result, LLMError):
                    page.agents_failed.append(name)
                    await self._on_llm_error(result, name)
                    continue
                if isinstance(result, BaseException):
                    raise result
                page.agents_run.append(name)
                if isinstance(result, VisionReview) and got.images:
                    extra += from_vision(n, got.images, result)
                    page.images_reviewed = len(result.images)
                    page.notes += [
                        f"vision_inspector, page {n}: {i.selector} - {i.verdict}: {i.rationale}"
                        for i in result.images
                        if i.verdict not in ("ok", "decorative_ok")
                    ]
                elif isinstance(result, SpecialistReview):
                    source = "keyboard" if name == "keyboard_navigator" else "aria"
                    extra += from_judgments(n, page.url, source, result.judgments)
                    findings += result.findings
                    page.notes += [
                        f"{name}, page {n}: {f.title} - {f.user_impact} "
                        f"[{', '.join(f.evidence_ids)}]"
                        for f in result.findings
                        if not f.false_positive
                    ]

        items = axe_items + aria_items + kb_items + extra
        dismissed = dismissed_ids(items, findings)
        page.dismissed = sorted(dismissed)
        page.evidence = [i for i in items if i.id not in dismissed]
        await self._event(
            "page.detected",
            "flow",
            {
                "page": page.url,
                "evidence": len(page.evidence),
                "dismissed": len(dismissed),
                "agents_run": page.agents_run,
                "tool_errors": sorted(page.tool_errors),
            },
        )

    @listen(detect)
    async def cluster(self) -> None:
        await self._step("cluster", self._cluster)

    async def _cluster(self) -> None:
        evidence = [
            e for p in sorted(self.state.pages, key=lambda p: p.page_index) for e in p.evidence
        ]
        clusters = baseline_clusters(evidence)
        agents = self.deps.agents
        if evidence and agents is not None and self._llm_usable():
            try:
                audit = await agents.audit(
                    self.state.crawl.final_url if self.state.crawl else self.state.start_url,
                    [p.url for p in self.state.pages if p.status == "audited"],
                    evidence,
                )
                clusters = finalize_clusters(audit.clusters, evidence)
            except LLMError as exc:
                await self._on_llm_error(exc, "auditor")
        self.state.clusters = clusters
        await self._event(
            "cluster.created",
            "auditor",
            {
                "clusters": len(clusters),
                "from_auditor": sum(c.origin == "auditor" for c in clusters),
                "evidence": len(evidence),
            },
        )

    @listen(cluster)
    async def triage(self) -> None:
        await self._step("triage", self._triage)

    async def _triage(self) -> None:
        draft: TriageDraft | None = None
        agents = self.deps.agents
        clusters = self.state.clusters
        if clusters and agents is not None and self._llm_usable():
            notes = [note for p in self.state.pages for note in p.notes]
            try:
                draft = await agents.triage(clusters, notes)
            except LLMError as exc:
                await self._on_llm_error(exc, "triage_lead")
        self.state.triaged = finalize_triage(draft, clusters, top_n=self.deps.settings.triage_top_n)
        await self._event(
            "triage.selected",
            "triage_lead",
            {
                "selected": [t.cluster_id for t in self.state.triaged if t.selected],
                "origin": "triage_lead" if draft else "baseline",
            },
        )


def _counts(result: object) -> dict[str, Any]:
    if isinstance(result, AxeResult):
        return {"violations": len(result.violations), "needs_review": len(result.incomplete)}
    if isinstance(result, AriaSnapshotResult):
        return {"issues": len(result.issues), "headings": len(result.headings)}
    if isinstance(result, KeyboardWalkResult):
        return {
            "issues": len(result.issues),
            "stops": len(result.stops),
            "ended_by": result.ended_by,
        }
    if isinstance(result, ImageCapture):
        return {"images": len(result.images), "captured": len(result.captured)}
    return {}


def origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"

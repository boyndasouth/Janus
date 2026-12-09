"""ScanFlow (SPEC §6): plan -> detect -> cluster -> triage -> prepare_fixes -> author_fixes <->
verify_fixes (router loop) -> final_audit -> write_report -> honesty_check.

Detection is deterministic and always runs. Agents add judgment when an LLM is usable; when it
isn't (no model configured, all providers failing, budget exhausted), each step falls back to
its deterministic answer and the state records why (SPEC §10 graceful degradation).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from crewai.flow.flow import Flow, listen, or_, router, start
from playwright.async_api import Browser
from playwright.async_api import Error as PlaywrightError
from pydantic import PrivateAttr

from janus.agents.clustering import baseline_clusters, finalize_clusters, finalize_triage
from janus.agents.crews import Agents
from janus.agents.evidence import (
    dismissed_ids,
    from_aria,
    from_axe,
    from_judgments,
    from_keyboard,
    from_vision,
)
from janus.agents.fix_author import FixRequest, ImageNote, fix_context
from janus.agents.fix_rules import build_proposal
from janus.agents.fixability import allowed_alt, plan_cluster, retry_on_decline
from janus.agents.report import (
    Facts,
    assemble,
    assert_report_honest,
    claim_lines,
    deterministic_report,
    facts,
    flagged_unchanged,
    render_facts,
    render_issues,
)
from janus.agents.scoring import site_score
from janus.core import tracing
from janus.core.config import Settings
from janus.core.failures import (
    CHECK_TIMEOUT,
    HONESTY_FAILED,
    INVALID_OUTPUT,
    TIME_BUDGET,
    ScanFailure,
    describe_failure,
    describe_llm_error,
    describe_tool_error,
)
from janus.core.honesty import HonestyError
from janus.core.persist import NullRecorder, ScanRecorder
from janus.core.ssrf import Resolver, UrlRejectedError, system_resolver
from janus.flows.remediate import (
    alt_values,
    cluster_counts,
    fix_on_page,
    fix_pages,
    open_findings,
    outcome_of,
    with_merged,
)
from janus.llm.client import EmitFn
from janus.llm.errors import (
    BudgetExceededError,
    CassetteMissError,
    LLMError,
    LLMUnavailableError,
    OutputValidationError,
    QuotaExhaustedError,
)
from janus.llm.ledger import TokenLedger
from janus.models.agents import CrawlPlan, PageTarget, SpecialistReview, TriageDraft, VisionReview
from janus.models.aria import AriaSnapshotResult
from janus.models.axe import AxeResult
from janus.models.crawl import CrawlResult
from janus.models.dom import ElementSnapshot
from janus.models.evidence import EvidenceItem
from janus.models.keyboard import KeyboardWalkResult
from janus.models.remediation import (
    Attempt,
    FinalAudit,
    FixAuthorOutput,
    RemediationItem,
    RemediationStatus,
    Verification,
)
from janus.models.report import CriticResult, Report, ReportDraft
from janus.models.scan import PageResult, ScanState
from janus.models.vision import ImageCapture
from janus.tools.aria import aria_snapshot
from janus.tools.axe import run_axe
from janus.tools.browser import PageSession, open_page
from janus.tools.consent import consent_banner_hidden
from janus.tools.crawl import crawl, normalize_url
from janus.tools.dom import element_snapshots
from janus.tools.keyboard import keyboard_walk
from janus.tools.verify import VERIFY_ERRORS, apply_and_retest, reaudit_page
from janus.tools.vision import capture_images

log = logging.getLogger(__name__)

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
    recorder: ScanRecorder = field(default_factory=NullRecorder)
    """Persists the state after every step (pages, clusters, fixes, report, scores)."""


@dataclass
class _Collected:
    axe: AxeResult | None = None
    aria: AriaSnapshotResult | None = None
    keyboard: KeyboardWalkResult | None = None
    images: ImageCapture | None = None


class ScanFlow(Flow[ScanState]):
    _deps: ScanDeps | None = PrivateAttr(default=None)
    _report_base: Report | None = PrivateAttr(default=None)
    _draft: ReportDraft | None = PrivateAttr(default=None)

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
                failure = describe_llm_error(exc)
                log.warning("scan %s: AI unavailable (%s): %s", self.state.scan_id, agent, exc)
                self.state.ai_unavailable = True
                self.state.ai_unavailable_reason = failure.message
                await self._event("ai.unavailable", "flow", failure.payload())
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

    def _tool_failure(self, exc: BaseException, tool: str, page: str | int) -> ScanFailure:
        """The public code + message for a tool error; the exception goes to the server log."""
        log.warning(
            "scan %s: %s failed on %s: %s: %s",
            self.state.scan_id, tool, page, type(exc).__name__, exc,
        )  # fmt: skip
        return describe_tool_error(exc)

    async def _step[T](self, name: str, body: Callable[[], Awaitable[T]]) -> T:
        started = time.monotonic()
        await self._event("step.started", "flow", {"step": name})
        with tracing.span(f"step.{name}", {"janus.step": name}) as span:
            try:
                result = await body()
            except Exception as exc:
                tracing.fail(span, describe_failure(exc).code)
                raise
        self._sync_usage()
        await self.deps.recorder.sync(self.state, name)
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
        result: T | None = None
        failure: ScanFailure | None = None
        with tracing.span(f"tool.{tool}", {"janus.tool": tool, "janus.agent": agent}) as span:
            # One slow check (axe on a huge page) fails on its own instead of using up the
            # scan's time budget; the page's other checks still run.
            limit = asyncio.timeout(self.deps.settings.tool_timeout_s)
            try:
                async with limit:
                    result = await body()
            except _TOOL_ERRORS as exc:
                if limit.expired():
                    log.warning(
                        "scan %s: %s exceeded %ss on %s",
                        self.state.scan_id, tool, self.deps.settings.tool_timeout_s, page.url,
                    )  # fmt: skip
                    failure = CHECK_TIMEOUT
                else:
                    failure = self._tool_failure(exc, tool, page.url)
                tracing.fail(span, failure.code)
            else:
                tracing.set_attributes(span, {"janus.tool.status": "ok"})
        if failure is not None:
            page.tool_errors[tool] = failure.message
            await self._event(
                "tool.failed", agent, {"tool": tool, "page": page.url} | failure.payload()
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
        origin: Literal["crawl_planner", "deterministic", "previous_scan"] = "deterministic"
        agents = deps.agents
        again = revisit_plan(result, self.state.revisit)
        if again is not None:
            plan, origin = again, "previous_scan"
        elif (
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
                    await self._not_audited(page, TIME_BUDGET.code, TIME_BUDGET.message)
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
                    async with opened() as session, self._banner_hidden(page, session):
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
                    async with opened() as session, self._banner_hidden(page, session):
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
                page,
                "page_load_failed",
                f"The page could not be loaded. {errors[0] if errors else ''}".strip(),
            )
        return out

    @asynccontextmanager
    async def _banner_hidden(self, page: PageResult, session: PageSession) -> AsyncGenerator[None]:
        """Hide a known consent banner for the keyboard walk or the screenshots (axe and the
        accessibility tree still audit it); recorded on the page for the report."""
        async with consent_banner_hidden(session.page) as name:
            if name is not None and page.consent_banner is None:
                page.consent_banner = name
                page.notes.append(
                    f"page {page.page_index}: a {name} cookie-consent banner was hidden for the "
                    "keyboard walk and image review; axe and the accessibility tree audited it"
                )
            yield

    async def _not_audited(self, page: PageResult, code: str, message: str) -> None:
        page.status = "not_audited"
        page.not_audited_reason = message
        await self._event(
            "page.not_audited", "flow", {"page": page.url, "code": code, "message": message}
        )

    async def _page_failed(self, page: PageResult, what: str, exc: Exception) -> None:
        failure = self._tool_failure(exc, what, page.url)
        page.tool_errors[what] = failure.message
        await self._event(
            "tool.failed", "flow", {"tool": what, "page": page.url} | failure.payload()
        )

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
                    page.image_judgments = list(result.images)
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

    # ---- Crew C: remediation (router loop, scripts/loop_test.py) ------------------------

    @listen(triage)
    async def prepare_fixes(self) -> None:
        await self._step("prepare_fixes", self._prepare_fixes)

    async def _prepare_fixes(self) -> None:
        state, settings = self.state, self.deps.settings
        if not state.fix_enabled:
            return
        by_id = {c.id: c for c in state.clusters}
        evidence = {e.id: e for p in state.pages for e in p.evidence}
        alts = alt_values(state.pages)
        for t in state.triaged:
            if not t.selected:
                continue
            item = plan_cluster(
                with_merged(by_id, t), evidence, alt_values=alts,
                max_pages=settings.verify_max_pages_per_fix,
            )  # fmt: skip
            item.findings = outcome_of(item, evidence)
            state.remediation[t.cluster_id] = item

        pending = [i for i in state.remediation.values() if i.status == "pending"]
        urls = {p.page_index: p.url for p in state.pages if p.status == "audited"}
        load_errors: dict[int, ScanFailure] = {}
        snaps: dict[tuple[int, str], ElementSnapshot] = {}
        for n in sorted({t.page_index for i in pending for t in i.targets}):
            selectors = [t.selector for i in pending for t in i.targets if t.page_index == n]
            await self._event(
                "tool.started", "fix_author", {"tool": "element_snapshots", "page": n}
            )
            try:
                async with open_page(
                    urls[n], browser=self.deps.browser, settings=settings,
                    resolver=self.deps.resolver,
                ) as session:  # fmt: skip
                    for snap in await element_snapshots(
                        session.page, n, selectors, settings=settings
                    ):
                        snaps[(n, snap.selector)] = snap
            except _TOOL_ERRORS as exc:
                load_errors[n] = self._tool_failure(exc, "element_snapshots", n)
                await self._event(
                    "tool.failed", "fix_author",
                    {"tool": "element_snapshots", "page": n} | load_errors[n].payload(),
                )  # fmt: skip
        state.element_snapshots = list(snaps.values())

        for item in pending:
            usable = [
                t for t in item.targets
                if (s := snaps.get((t.page_index, t.selector))) is not None and s.patchable
            ]  # fmt: skip
            if not usable:
                pages = sorted({t.page_index for t in item.targets})
                why = " ".join(
                    dict.fromkeys(load_errors[p].message for p in pages if p in load_errors)
                )
                self._settle(
                    item,
                    "needs_human",
                    f"the page could not be loaded to prepare a fix. {why}"
                    if why
                    else "the affected element could not be found exactly once on a fresh load",
                )
            elif len(usable) < len(item.targets):
                skipped = [t.selector for t in item.targets if t not in usable]
                item.targets = usable
                item.reason = f"not patchable on a fresh load: {', '.join(skipped)}"
        for item in state.remediation.values():
            await self._event(
                "fix.prepared",
                "fix_author",
                {
                    "cluster_id": item.cluster_id,
                    "fixable": item.status == "pending",
                    "status": item.status,
                    "reason": item.reason,
                    "targets": len(item.targets),
                },
            )

    def _settle(self, item: RemediationItem, status: RemediationStatus, reason: str) -> None:
        item.status = status
        item.reason = reason
        evidence = {e.id: e for p in self.state.pages for e in p.evidence}
        item.findings = outcome_of(item, evidence)

    def _partly_fixed(self, item: RemediationItem, verification: Verification) -> bool:
        """Settle as partly_fixed when the fix verified for some findings and the rest need a
        person or have no automatic fix. A rejected finding never makes an issue partly fixed."""
        found = verification.findings
        if any(f.status == "rejected" for f in found):
            return False
        verified = [f for f in found if f.status == "verified"]
        if verification.status == "verified":
            if not open_findings(item):
                return False
        elif verification.status != "needs_human" or not verified:
            return False
        open_parts = [f for f in found if f.status != "verified"] + open_findings(item)
        kinds = list(dict.fromkeys(f.kind for f in verified))
        notes = list(dict.fromkeys(f"{f.kind}: {f.reason}" for f in open_parts))
        self._settle(
            item, "partly_fixed",
            f"fix verified for {', '.join(kinds)}; still open: {'; '.join(notes)}",
        )  # fmt: skip
        return True

    def _fix_blocker(self) -> tuple[str, bool] | None:
        """Why no Fix Author call may start now: (reason, is a budget stop)."""
        state, settings, ledger = self.state, self.deps.settings, self.deps.ledger
        if self.deps.agents is None or state.ai_unavailable:
            why = state.ai_unavailable_reason or "No AI model is configured."
            return f"AI unavailable, and fixes are written by AI. {why}", False
        if state.partial_reason:
            return state.partial_reason, True
        left = ledger.requests_left()
        if left is not None and left < 1:
            return "the LLM request budget for this scan is used up", True
        need = settings.fix_round_reserve_s + settings.report_reserve_s
        if ledger.elapsed_s + need > settings.max_scan_seconds:
            return "not enough scan time left for another fix round", True
        try:
            ledger.check()
        except BudgetExceededError as exc:
            return str(exc), True
        return None

    async def _stop_remediation(
        self, reason: str, budget: bool, items: list[RemediationItem]
    ) -> None:
        for item in items:
            if item.status == "rejected" and item.last and item.last.verification:
                self._settle(
                    item,
                    "needs_human",
                    f"fix rejected ({item.last.verification.reason}); not retried: {reason}",
                )
            elif item.status in ("pending", "rejected"):
                self._settle(item, "not_attempted", f"not attempted: {reason}")
        if items and budget and self.state.remediation_stopped is None:
            self.state.remediation_stopped = reason
            await self._event(
                "remediation.stopped", "flow",
                {"reason": reason, "issues": [i.cluster_id for i in items]},
            )  # fmt: skip

    def _fix_request(self, item: RemediationItem) -> FixRequest:
        state = self.state
        by_id = {c.id: c for c in state.clusters}
        evidence = {e.id: e for p in state.pages for e in p.evidence}
        snaps = {(s.page_index, s.selector): s for s in state.element_snapshots}
        judgments = {(p.page_index, j.selector): j for p in state.pages for j in p.image_judgments}
        images: list[ImageNote] = []
        for t in item.targets:
            j = judgments.get((t.page_index, t.selector))
            alt = allowed_alt(j.verdict, j.suggested_alt) if j else None
            if j is not None and alt is not None:
                images.append(ImageNote(t.page_index, t.selector, j.verdict, j.description, alt))
        triaged = next((t for t in state.triaged if t.cluster_id == item.cluster_id), None)
        return FixRequest(
            cluster=by_id[item.cluster_id],
            plan=item,
            evidence=[evidence[e] for e in item.evidence_ids if e in evidence],
            snapshots=[snaps[(t.page_index, t.selector)] for t in item.targets
                       if (t.page_index, t.selector) in snaps],
            why=triaged.rationale if triaged and triaged.origin == "triage_lead" else "",
            images=images,
            previous=item.last if item.status == "rejected" else None,
        )  # fmt: skip

    @listen(or_(prepare_fixes, "retry"))
    async def author_fixes(self) -> None:
        await self._step("author_fixes", self._author_fixes)

    async def _author_fixes(self) -> None:
        state, settings = self.state, self.deps.settings
        max_attempts = 1 + settings.fix_max_retries
        todo = [
            i for i in state.remediation.values()
            if i.status in ("pending", "rejected") and len(i.attempts) < max_attempts
            and (i.last is None or i.last.verification is not None)
        ]  # fmt: skip
        if not todo:
            return
        counted = False
        size = max(1, settings.fix_batch_size)
        batches = [todo[n : n + size] for n in range(0, len(todo), size)]
        declined: list[tuple[RemediationItem, FixRequest, str]] = []
        for b, batch in enumerate(batches):
            blocker = self._fix_blocker()
            if blocker is not None:
                rest = [i for later in batches[b:] for i in later]
                await self._stop_remediation(*blocker, rest)
                await self._announce_needs_human([i for i, _, _ in declined])
                return
            agents = self.deps.agents
            if agents is None:  # _fix_blocker already refused this; keeps the type checker happy
                return
            requests = [self._fix_request(i) for i in batch]
            if not counted:
                state.fix_rounds += 1
                counted = True
            try:
                out = await agents.author_fixes(requests)
            except LLMError as exc:
                await self._on_llm_error(exc, "fix_author")
                if isinstance(exc, OutputValidationError):
                    log.warning("scan %s: fix author output invalid: %s", state.scan_id, exc)
                    for item in batch:
                        self._settle(
                            item, "needs_human",
                            f"the Fix Author's output failed validation twice. "
                            f"{INVALID_OUTPUT.message}",
                        )  # fmt: skip
                    continue
                rest = [i for later in batches[b:] for i in later]
                fallback = (describe_llm_error(exc).message, True)
                await self._stop_remediation(*(self._fix_blocker() or fallback), rest)
                await self._announce_needs_human([i for i, _, _ in declined])
                return
            declined += await self._apply_fix_output(batch, requests, out, retry_declines=True)
        await self._retry_declined(declined)

    async def _apply_fix_output(
        self,
        batch: list[RemediationItem],
        requests: list[FixRequest],
        out: FixAuthorOutput,
        *,
        retry_declines: bool,
    ) -> list[tuple[RemediationItem, FixRequest, str]]:
        """Turn the Fix Author's answer into proposals (verified later) or settled items.

        Returns the issues declined on their first try whose kinds are usually fixable
        (fixability.RETRY_ON_DECLINE), when `retry_declines`: they are settled `needs_human`
        for now and get one more call on the next model (`_retry_declined`)."""
        settings = self.deps.settings
        drafts = {d.cluster_id: d for d in out.fixes}
        cannot = {c.cluster_id: c.reason for c in out.cannot_fix}
        ctx = fix_context(requests, settings)
        declined: list[tuple[RemediationItem, FixRequest, str]] = []
        for item, request in zip(batch, requests, strict=True):
            draft = drafts.get(item.cluster_id)
            if draft is None and item.cluster_id in out.invalid:
                self._settle(
                    item, "needs_human",
                    f"the Fix Author's fix for this issue failed validation twice. "
                    f"{INVALID_OUTPUT.message}",
                )  # fmt: skip
                await self._event(
                    "fix.needs_human", "fix_author",
                    {"cluster_id": item.cluster_id, "reason": item.reason},
                )  # fmt: skip
                continue
            if draft is None:
                why = cannot.get(item.cluster_id, "no fix was proposed")
                self._settle(item, "needs_human", f"Fix Author: {why}")
                if (
                    retry_declines and not item.attempts and not item.decline_retry
                    and retry_on_decline(item.kinds)
                ):  # fmt: skip
                    declined.append((item, request, why))
                    continue
                await self._event(
                    "fix.needs_human", "fix_author",
                    {"cluster_id": item.cluster_id, "reason": item.reason},
                )  # fmt: skip
                continue
            proposal = build_proposal(
                draft, ctx.clusters[item.cluster_id], request.cluster, len(item.attempts) + 1
            )
            if item.status == "needs_human":  # a declined issue the next model did fix
                item.status, item.reason = "pending", None
            item.attempts.append(Attempt(proposal=proposal))
            await self._event(
                "fix.proposed", "fix_author",
                {"cluster_id": item.cluster_id, "attempt": proposal.attempt,
                 "patch_type": proposal.patch_type, "edits": len(proposal.edits),
                 "wording_review": proposal.wording_review},
            )  # fmt: skip
        return declined

    async def _retry_declined(
        self, declined: list[tuple[RemediationItem, FixRequest, str]]
    ) -> None:
        """One call on the next live model for issues declined on their first try. It is a
        normal request: counted by the budget, refused for exhausted providers, and its
        drafts go through the same validation and the Verifier. A second decline stays
        `needs_human`, as does anything that stops the call."""
        if not declined:
            return
        agents = self.deps.agents
        if (
            agents is None
            or self._fix_blocker() is not None
            or not agents.can_retry_on_next_model()
        ):
            await self._announce_needs_human([item for item, _, _ in declined])
            return
        items = [item for item, _, _ in declined]
        requests = [replace(request, declined=why) for _, request, why in declined]
        for item in items:
            item.decline_retry = True
        await self._event(
            "fix.retry",
            "flow",
            {"cluster_ids": [i.cluster_id for i in items], "reason": "declined"},
        )
        try:
            out = await agents.author_declined(requests)
        except LLMError as exc:
            await self._on_llm_error(exc, "fix_author")
            await self._announce_needs_human(items)
            return
        await self._apply_fix_output(items, requests, out, retry_declines=False)

    async def _announce_needs_human(self, items: list[RemediationItem]) -> None:
        for item in items:
            await self._event(
                "fix.needs_human",
                "fix_author",
                {"cluster_id": item.cluster_id, "reason": item.reason},
            )

    @router(author_fixes)
    async def verify_fixes(self) -> str:
        return await self._step("verify_fixes", self._verify_fixes)

    async def _verify_fixes(self) -> str:
        state, settings = self.state, self.deps.settings
        max_attempts = 1 + settings.fix_max_retries
        urls = {p.page_index: p.url for p in state.pages if p.status == "audited"}
        evidence = {e.id: e for p in state.pages for e in p.evidence}
        waiting = [i for i in state.remediation.values() if i.last and i.last.verification is None]
        limit = asyncio.Semaphore(max(1, settings.verify_parallelism))

        async def one(item: RemediationItem) -> None:
            last = item.last
            if last is None:
                return
            proposal = last.proposal
            async with limit:
                await self._event(
                    "verify.started", "verifier",
                    {"cluster_id": item.cluster_id, "attempt": proposal.attempt},
                )  # fmt: skip
                verification = await apply_and_retest(
                    urls,
                    proposal,
                    [evidence[e] for e in item.evidence_ids if e in evidence],
                    item.targets,
                    browser=self.deps.browser,
                    settings=settings,
                    resolver=self.deps.resolver,
                    evidence_dir=settings.evidence_dir / state.scan_id,
                )
            last.verification = verification
            if self._partly_fixed(item, verification):
                pass  # every human_kinds entry is an open finding (fixability.plan_cluster)
            elif verification.status == "rejected" and len(item.attempts) >= max_attempts:
                self._settle(
                    item, "needs_human",
                    f"fix rejected {len(item.attempts)} times; last: {verification.reason}",
                )  # fmt: skip
            else:
                self._settle(item, verification.status, verification.reason)
            await self._event(
                "verify.finished", "verifier",
                {"cluster_id": item.cluster_id, "attempt": proposal.attempt,
                 "status": verification.status, "before": verification.violations_before,
                 "after": verification.violations_after,
                 "new": len(verification.new_violations)},
            )  # fmt: skip
            if item.status == "needs_human":
                await self._event(
                    "fix.needs_human", "verifier",
                    {"cluster_id": item.cluster_id, "reason": item.reason},
                )  # fmt: skip
            elif item.status == "partly_fixed":
                verified = [f.kind for f in item.findings if f.status == "verified"]
                still = [f.kind for f in item.findings if f.status != "verified"]
                await self._event(
                    "fix.partly_fixed", "verifier",
                    {"cluster_id": item.cluster_id,
                     "verified_kinds": list(dict.fromkeys(verified)),
                     "open_kinds": list(dict.fromkeys(still)), "reason": item.reason},
                )  # fmt: skip

        await asyncio.gather(*(one(i) for i in waiting))
        retry = [i for i in state.remediation.values() if i.status == "rejected"]
        if not retry:
            return "report"
        blocker = self._fix_blocker()
        if state.fix_rounds >= max_attempts:  # safety net: the loop always ends
            blocker = ("fix round limit reached", False)
        if blocker is not None:
            await self._stop_remediation(*blocker, retry)
            return "report"
        await self._event("fix.retry", "flow", {"cluster_ids": [i.cluster_id for i in retry]})
        return "retry"

    @listen("report")
    async def final_audit(self) -> None:
        await self._step("final_audit", self._final_audit)

    async def _final_audit(self) -> None:
        state, settings = self.state, self.deps.settings
        audited = [p for p in state.pages if p.status == "audited"]
        state.score_before = site_score([p.evidence for p in audited])
        verified = [
            i for i in state.remediation.values() if i.status in ("verified", "partly_fixed")
        ]
        if not verified:
            state.final_audit = FinalAudit(ran=False, skipped_reason="no verified fixes")
            return
        if self.deps.ledger.elapsed_s >= settings.max_scan_seconds:
            state.final_audit = FinalAudit(
                ran=False, skipped_reason="the scan time budget ran out before the re-audit"
            )
            return
        audit = FinalAudit(ran=True)
        audit_errors: list[dict[str, Any]] = []
        evidence = {e.id: e for p in audited for e in p.evidence}
        urls = {p.page_index: p.url for p in audited}
        for n in sorted({n for i in verified for n in fix_pages(i)} & set(urls)):
            survivors = [i for i in verified if n in fix_pages(i)]
            for _ in range(2):  # a second pass without fixes that failed together
                fixes = [fix_on_page(i, n, evidence) for i in survivors]

                def load(url: str = urls[n]) -> Any:
                    return open_page(
                        url, browser=self.deps.browser, settings=settings,
                        resolver=self.deps.resolver,
                    )  # fmt: skip

                try:
                    result = await reaudit_page(load, fixes, page_index=n, settings=settings)
                except VERIFY_ERRORS as exc:
                    failure = self._tool_failure(exc, "reaudit_page", n)
                    audit.errors.append(f"page {n}: {failure.message}")
                    audit_errors.append({"page": n} | failure.payload())
                    break
                failed = dict(result.failed)
                if result.new:
                    news = ", ".join(f"{f.source} '{f.kind}' on {f.selector}" for f in result.new)
                    failed |= {
                        i.cluster_id: f"with all fixes applied together, new violations "
                        f"appeared ({news})"
                        for i in survivors
                    }
                for cid, why in failed.items():
                    audit.downgraded[cid] = why
                survivors = [i for i in survivors if i.cluster_id not in failed]
                if not failed:
                    audit.pages.append(n)
                    audit.evidence[n] = (
                        from_axe(n, result.after.axe)
                        + from_aria(n, result.after.aria)
                        + (from_keyboard(n, result.after.keyboard) if result.after.keyboard else [])
                    )
                    break
                if not survivors:
                    break
        for item in verified:
            if item.cluster_id in audit.downgraded:
                item.combined_ok = False
                self._settle(
                    item, "needs_human",
                    f"verified alone, but {audit.downgraded[item.cluster_id]}",
                )  # fmt: skip
            elif all(n in audit.pages for n in fix_pages(item)):
                item.combined_ok = True
        audit.clusters = cluster_counts(state.clusters, audited, audit.evidence)
        state.final_audit = audit
        if not audit.errors:
            state.score_after = site_score(
                [
                    audit.evidence[p.page_index] if p.page_index in audit.evidence else p.evidence
                    for p in audited
                ]
            )
        await self._event(
            "audit.final", "verifier",
            {"pages": audit.pages, "score_before": state.score_before,
             "score_after": state.score_after, "downgraded": sorted(audit.downgraded),
             "errors": audit_errors},
        )  # fmt: skip

    # ---- Crew D: reporting -----------------------------------------------------------------

    def _report_blocker(self) -> str | None:
        """Why the next reporting LLM call may not start (the report is then deterministic)."""
        state, settings, ledger = self.state, self.deps.settings, self.deps.ledger
        if self.deps.agents is None or state.ai_unavailable:
            return f"AI unavailable: {state.ai_unavailable_reason or 'No AI model is configured.'}"
        if not state.fix_enabled:
            return (
                "fixing was turned off for this scan, so only the automated-check report is shown"
            )
        if state.quota_exhausted:
            return "every model in a chain is out of daily quota"
        left = ledger.requests_left()
        if left is not None and left < 1:
            return "the LLM request budget for this scan is used up"
        if ledger.elapsed_s >= settings.max_scan_seconds:
            return "the scan time budget is used up"
        if ledger.total_tokens >= settings.max_tokens_per_scan:
            return "the scan token budget is used up"
        return None

    def _report_context(self, f: Facts) -> dict[str, Any]:
        return {
            "refs": f.refs,
            "cluster_ids": {c.id for c in f.clusters},
            "numbers": f.numbers,
            "banned": list(self.deps.settings.honesty_banned_phrases),
        }

    @listen(final_audit)
    async def write_report(self) -> None:
        await self._step("write_report", self._write_report)

    async def _write_report(self) -> None:
        state = self.state
        base = deterministic_report(state)
        self._report_base = base
        self._draft = None
        blocker = self._report_blocker()
        agents = self.deps.agents
        if blocker is not None or agents is None:
            state.report = base.model_copy(update={"origin_note": blocker})
            await self._event(
                "report.drafted",
                "compliance_reporter",
                {"origin": "deterministic", "reason": blocker},
            )
            return
        f = facts(state)
        try:
            self._draft = await agents.write_report(
                facts=render_facts(state, f),
                issues=render_issues(base),
                context=self._report_context(f),
            )
        except LLMError as exc:
            await self._on_llm_error(exc, "compliance_reporter")
            failure = describe_llm_error(exc)
            log.warning("scan %s: compliance reporter failed: %s", state.scan_id, exc)
            note = f"the Compliance Reporter's output could not be used. {failure.message}"
            state.report = base.model_copy(update={"origin_note": note})
            await self._event(
                "report.drafted", "compliance_reporter",
                {"origin": "deterministic", "code": failure.code, "reason": note},
            )  # fmt: skip
            return
        await self._event("report.drafted", "compliance_reporter", {"origin": "ai"})

    @listen(write_report)
    async def honesty_check(self) -> None:
        await self._step("honesty_check", self._honesty_check)

    async def _honesty_check(self) -> None:
        state = self.state
        base, draft, agents = self._report_base, self._draft, self.deps.agents
        if base is None:  # write_report always sets it; keeps the type checker happy
            base = deterministic_report(state)
        final = state.report or base
        critic = CriticResult()
        if draft is not None and agents is not None:
            f = facts(state)
            claims, claim_ids = claim_lines(assemble(base, draft, critic, set()))
            blocker = self._report_blocker()
            revised: ReportDraft | None = None
            flagged: set[str] = set()
            if blocker is not None:
                critic.note = f"Honesty Critic skipped ({blocker}); code checks still applied"
            else:
                try:
                    review = await agents.critique(
                        facts=render_facts(state, f), claims=claims, claim_ids=claim_ids
                    )
                    critic = CriticResult(ran=True, passes=1, violations=review.violations)
                    flagged = {v.claim for v in review.violations}
                    await self._event(
                        "critic.finished", "honesty_critic",
                        {"passed": not review.violations,
                         "violations": [v.model_dump() for v in review.violations]},
                    )  # fmt: skip
                except LLMError as exc:
                    await self._on_llm_error(exc, "honesty_critic")
                    log.warning("scan %s: honesty critic failed: %s", state.scan_id, exc)
                    critic.note = (
                        f"Honesty Critic unavailable. {describe_llm_error(exc).message} "
                        "Code checks still applied."
                    )
            if flagged and self._report_blocker() is None:
                try:
                    revised = await agents.write_report(
                        facts=render_facts(state, f),
                        issues=render_issues(base),
                        context=self._report_context(f),
                        critic=critic.violations,
                    )
                    critic.revised = True
                    await self._event("report.revised", "compliance_reporter", {})
                except LLMError as exc:
                    await self._on_llm_error(exc, "compliance_reporter")
            drop = flagged_unchanged(draft, revised, flagged)
            final = assemble(base, revised or draft, critic, drop)
        banned = list(self.deps.settings.honesty_banned_phrases)
        try:
            assert_report_honest(final, banned)
        except HonestyError as exc:
            # never publish it; the template report is checked the same way below
            log.warning("scan %s: AI report withheld: %s", state.scan_id, exc)
            await self._event("report.withheld", "honesty_critic", HONESTY_FAILED.payload())
            final = base.model_copy(
                update={
                    "origin_note": "the AI-written report was withheld because it failed the "
                    "honesty check",
                    "critic": critic.model_copy(
                        update={"note": "AI-written text withheld: it failed the honesty check"}
                    ),
                }
            )
            assert_report_honest(final, banned)
        state.report = final
        state.critic_passes = final.critic.passes
        await self._event(
            "report.final", "honesty_critic",
            {"origin": final.origin, "critic_passes": final.critic.passes,
             "dropped": final.critic.dropped, "banned_hits": 0},
        )  # fmt: skip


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


def revisit_plan(result: CrawlResult, revisit: list[str]) -> CrawlPlan | None:
    """A re-scan's plan: the earlier scan's pages that this crawl found again (so robots.txt,
    the site boundary and SSRF checks still apply), in their earlier order, up to the budget.
    None when nothing is left to revisit: the scan plans its pages as usual."""
    found = {c.url: c for c in result.candidates}
    pages: list[PageTarget] = []
    for url in revisit:
        candidate = found.get(normalize_url(url) or url)
        if candidate is None or any(p.url == candidate.url for p in pages):
            continue
        pages.append(
            PageTarget(
                url=candidate.url,
                reason="re-scan: audited in the scan this one repeats",
                template_guess=candidate.pattern,
            )
        )
    if not pages:
        return None
    return CrawlPlan.model_construct(pages=pages[: result.page_budget])

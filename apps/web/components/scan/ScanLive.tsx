"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { SCAN_STATUS } from "@/components/ui/scan-status";
import { Stamp } from "@/components/ui/Stamp";
import { browserCall } from "@/lib/browser-api";
import { caseNumber, LIVE } from "@/lib/copy/inspection";
import { publicEnv } from "@/lib/env";
import { ApiError } from "@/lib/errors";
import { AGENTS, STEP_AGENTS, STEP_LABELS } from "@/lib/events/agents";
import { endScan, fixCounts, initialState, reduceScan } from "@/lib/events/reduce";
import { useScanEvents } from "@/lib/events/use-scan-events";
import type { Cluster, ScanSummary } from "@/lib/types";

import { LiveResults } from "@/components/results/LiveResults";

import { AgentList } from "./AgentList";
import { CopyLink } from "./CopyLink";
import { LiveRegion } from "./LiveRegion";
import { QueueBanner } from "./QueueBanner";
import { RescanActions } from "./RescanActions";
import { ScoreCard } from "./ScoreCard";
import { Timeline } from "./Timeline";

const AgentGraph = dynamic(() => import("./AgentGraph"), {
  ssr: false,
  loading: () => <div className="h-[300px]" />,
});

const STATUS = SCAN_STATUS;

function stamped(iso: string | null | undefined): string {
  return iso ? new Date(iso).toLocaleString("en", { dateStyle: "medium", timeStyle: "short" }) : "–";
}

/** "Verifier (Verifying fixes)": the agents of the step running now. */
function onDuty(step: string | null, finished: boolean): string {
  if (!step) return finished ? LIVE.visitClosed : LIVE.offDuty;
  const names = (STEP_AGENTS[step] ?? []).map((id) => AGENTS.find((a) => a.id === id)!.name);
  const label = STEP_LABELS[step] ?? step;
  return names.length ? `${names.join(", ")} (${label})` : label;
}

const REFRESH_ON = new Set(["step.finished", "verify.finished", "audit.final", "scan.finished"]);

function host(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

export function ScanLive({
  scanId,
  slug: givenSlug,
  earlierSlug = null,
}: {
  scanId: string;
  slug: string | null;
  /** A re-scan opened from the earlier scan's page: that scan's share code, for the compare link. */
  earlierSlug?: string | null;
}) {
  const [summary, setSummary] = useState<ScanSummary | null>(null);
  const [clusters, setClusters] = useState<Cluster[] | null>(null);
  const [problem, setProblem] = useState<"not_found" | "error" | null>(null);
  const slug = givenSlug ?? summary?.share_slug ?? null;
  const stream = useScanEvents({ apiUrl: publicEnv.apiUrl, scanId, slug });

  const live = useMemo(() => {
    const state = stream.events.reduce(reduceScan, initialState());
    return stream.ended === undefined ? state : endScan(state, stream.ended);
  }, [stream.events, stream.ended]);

  const load = useCallback(async () => {
    try {
      const access = { slug: givenSlug ?? undefined };
      const next = await browserCall(
        (api) => api.GET("/api/scans/{scan_id}", { params: { path: { scan_id: scanId } } }),
        access,
      );
      setSummary(next);
      if (next.status !== "queued") {
        const issues = await browserCall(
          (api) => api.GET("/api/scans/{scan_id}/issues", { params: { path: { scan_id: scanId } } }),
          { slug: givenSlug ?? next.share_slug },
        );
        setClusters(issues.clusters);
      }
    } catch (error) {
      setProblem(error instanceof ApiError && error.status === 404 ? "not_found" : "error");
    }
  }, [scanId, givenSlug]);

  // first load, then poll while queued (position and estimate change)
  useEffect(() => {
    const timer = setTimeout(() => void load(), 0);
    return () => clearTimeout(timer);
  }, [load]);
  useEffect(() => {
    if (summary?.status !== "queued") return;
    const timer = setInterval(() => void load(), 5000);
    return () => clearInterval(timer);
  }, [summary?.status, load]);

  // refetch (debounced) when results change, and once more when the stream ends
  const seen = useRef(0);
  const dirty = useRef(false);
  useEffect(() => {
    const fresh = stream.events.slice(seen.current);
    seen.current = stream.events.length;
    const ended = stream.ended !== undefined;
    if (ended || fresh.some((e) => REFRESH_ON.has(e.type))) dirty.current = true;
    if (!dirty.current) return;
    // a newer event restarts the wait; the refetch is never dropped (dirty stays set)
    const timer = setTimeout(
      () => {
        dirty.current = false;
        void load();
      },
      ended ? 0 : 800,
    );
    return () => clearTimeout(timer);
  }, [stream.events, stream.ended, load]);

  // the status seen first; a stamp that changes after it gets one "thunk" (never on page load)
  const [firstStatus, setFirstStatus] = useState<string | null>(null);

  const titles = useMemo(
    () => Object.fromEntries((clusters ?? []).map((c) => [c.id, c.title])),
    [clusters],
  );

  if (problem === "not_found") {
    return (
      <div className="py-16">
        <h1 className="font-display text-4xl font-semibold">Scan not found</h1>
        <p className="mt-3 max-w-xl text-ink-soft">
          This scan does not exist, or this link does not include its share code. Ask the person
          who ran it for the share link.
        </p>
        <Link href="/" className="mt-6 inline-block underline underline-offset-4">
          Scan a site
        </Link>
      </div>
    );
  }

  const status = summary
    ? live.status === "waiting" || live.status === "running"
      ? summary.status
      : live.status
    : "queued";
  const badge = STATUS[status] ?? STATUS.running!;
  if (summary && firstStatus === null) setFirstStatus(status);
  const finished = stream.ended !== undefined || ["completed", "partial", "failed"].includes(status);
  const scoreBefore = live.scoreBefore ?? summary?.score_before ?? null;
  const scoreAfter = live.scoreAfter ?? summary?.score_after ?? null;

  return (
    <div className="py-10">
      <LiveRegion events={stream.events} />
      <div className="flex flex-wrap items-start justify-between gap-4 border-b-2 border-ink pb-5">
        <div className="min-w-0">
          <p className="font-mono text-sm text-ink-soft">
            {LIVE.caseNo} {caseNumber(scanId, summary?.created_at)} ·{" "}
            {summary?.started_at ? `${LIVE.visitBegan} ${stamped(summary.started_at)}` : LIVE.visitPending}
          </p>
          <p className="mt-3 text-sm font-semibold">{LIVE.premises}</p>
          <h1 className="font-display text-4xl font-extrabold break-all">
            {summary ? host(summary.start_url) : "Loading…"}
          </h1>
          {summary && <p className="mt-1 font-mono text-sm break-all text-ink-soft">{summary.start_url}</p>}
          <p className="mt-3">
            <span className="font-semibold">{LIVE.onDuty}: </span>
            {onDuty(live.step, finished)}
          </p>
          <div className="mt-4">
            <Stamp key={status} ink={badge.ink} animate={firstStatus !== null && status !== firstStatus}>
              {badge.word}
            </Stamp>
          </div>
        </div>
        {slug && <CopyLink slug={slug} />}
      </div>

      {problem === "error" && (
        <p role="alert" className="mt-6 rounded-sm border-2 border-rejected bg-rejected-soft p-3">
          The results could not be loaded right now. The scan keeps running; this page will
          update when the connection returns.
        </p>
      )}
      {summary?.status === "queued" && !stream.events.length && (
        <div className="mt-6">
          <QueueBanner summary={summary} />
        </div>
      )}
      {live.failure && (
        <p role="alert" className="mt-6 rounded-sm border-2 border-rejected bg-rejected-soft p-3">
          {live.failure}
        </p>
      )}
      {live.aiUnavailable && (
        <p className="carbon mt-6 rounded-sm border-2 border-ink p-3">
          AI analysis unavailable: showing automated checks. {live.aiUnavailable}
        </p>
      )}
      {stream.connection === "reconnecting" && !finished && (
        <p className="mt-4 text-sm text-ink-soft">Connection lost; reconnecting…</p>
      )}

      <section aria-labelledby="route-heading" className="sheet relative mt-10 rounded-sm">
        <svg aria-hidden="true" focusable="false" width="120" height="30" viewBox="0 0 120 30" className="clip-art">
          <rect x="1.5" y="1.5" width="117" height="27" rx="5" fill="var(--cabinet)" stroke="var(--rule-strong)" strokeWidth="2" />
          <rect x="44" y="9" width="32" height="10" rx="5" fill="var(--paper)" stroke="var(--rule-strong)" strokeWidth="1.5" />
        </svg>
        <h2 id="route-heading" className="border-b border-rule-strong px-4 pt-6 pb-2 font-mono text-sm font-medium tracking-wide uppercase">
          {LIVE.route}
        </h2>
        <figure className="px-2">
          <AgentGraph agents={live.agents} activeEdges={live.activeEdges} />
          <figcaption className="px-2 pb-3 text-sm text-ink-soft">
            {LIVE.routeCaption} Drawn with{" "}
            <a href="https://reactflow.dev" className="underline underline-offset-2">
              React Flow
            </a>
            .
          </figcaption>
        </figure>
        <AgentList agents={live.agents} notes={live.notes} />
      </section>

      <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
        <section aria-labelledby="log-heading" className="carbon rounded-sm border border-rule-strong p-4">
          <h2 id="log-heading" className="mb-3 font-mono text-sm font-medium tracking-wide uppercase">
            {LIVE.log}
          </h2>
          <Timeline events={stream.events} titles={titles} />
        </section>
        <div>
          <ScoreCard before={scoreBefore} after={scoreAfter} counts={fixCounts(live)} finished={finished} />
        </div>
      </div>

      {summary && (
        <section aria-labelledby="office-heading" className="office-use mt-6 rounded-sm p-4 text-sm">
          <h2 id="office-heading" className="font-mono font-medium tracking-wide uppercase">
            {LIVE.officeUse}
          </h2>
          <dl className="mt-2 grid gap-x-6 gap-y-2 sm:grid-cols-3">
            {[
              [LIVE.officeCaseId, <span key="id" className="font-mono break-all">{scanId}</span>],
              [LIVE.officeReceived, stamped(summary.created_at)],
              [LIVE.officeBegan, stamped(summary.started_at)],
              [LIVE.officeClosed, stamped(summary.finished_at)],
              [LIVE.officePages, String(summary.page_budget)],
              [LIVE.officeTokens, summary.tokens_used.toLocaleString("en")],
            ].map(([term, value]) => (
              <div key={String(term)}>
                <dt className="text-ink-soft">{term}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}

      {summary && finished && <RescanActions summary={summary} slug={slug} earlierSlug={earlierSlug} />}

      {summary && slug && summary.status !== "queued" && (
        <LiveResults
          scanId={scanId}
          slug={slug}
          clusters={clusters}
          final={finished}
          meta={
            summary
              ? { scanId, startUrl: summary.start_url, createdAt: summary.created_at, finishedAt: summary.finished_at }
              : undefined
          }
          onExpired={() => void load()}
        />
      )}
    </div>
  );
}

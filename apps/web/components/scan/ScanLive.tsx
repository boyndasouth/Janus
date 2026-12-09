"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Badge, type Tone } from "@/components/ui/StatusBadge";
import { browserCall } from "@/lib/browser-api";
import { publicEnv } from "@/lib/env";
import { ApiError } from "@/lib/errors";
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

const STATUS: Record<string, { tone: Tone; word: string }> = {
  queued: { tone: "accent", word: "Queued" },
  running: { tone: "accent", word: "Running" },
  completed: { tone: "verified", word: "Completed" },
  partial: { tone: "human", word: "Partial results" },
  failed: { tone: "rejected", word: "Failed" },
};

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
  const finished = stream.ended !== undefined || ["completed", "partial", "failed"].includes(status);
  const scoreBefore = live.scoreBefore ?? summary?.score_before ?? null;
  const scoreAfter = live.scoreAfter ?? summary?.score_after ?? null;

  return (
    <div className="py-10">
      <LiveRegion events={stream.events} />
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="font-mono text-sm text-ink-soft">Scan of</p>
          <h1 className="font-display text-4xl font-semibold break-all">
            {summary ? host(summary.start_url) : "Loading…"}
          </h1>
          <div className="mt-2 flex flex-wrap items-center gap-3">
            <Badge tone={badge.tone}>{badge.word}</Badge>
            {summary && <span className="font-mono text-sm break-all text-ink-soft">{summary.start_url}</span>}
          </div>
        </div>
        {slug && <CopyLink slug={slug} />}
      </div>

      {problem === "error" && (
        <p role="alert" className="mt-6 rounded-sm border border-rejected/50 bg-rejected-soft p-3">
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
        <p role="alert" className="mt-6 rounded-sm border border-rejected/50 bg-rejected-soft p-3">
          {live.failure}
        </p>
      )}
      {live.aiUnavailable && (
        <p className="mt-6 rounded-sm border border-human/50 bg-human-soft p-3">
          AI analysis unavailable: showing automated checks. {live.aiUnavailable}
        </p>
      )}
      {stream.connection === "reconnecting" && !finished && (
        <p className="mt-4 text-sm text-ink-soft">Connection lost; reconnecting…</p>
      )}

      <section aria-labelledby="agents-heading" className="mt-8 rounded-sm border border-rule bg-surface">
        <h2 id="agents-heading" className="border-b border-rule px-4 py-2 font-mono text-xs tracking-wide text-ink-soft uppercase">
          Agents
        </h2>
        <figure className="overflow-x-auto px-2">
          <div className="min-w-[880px]">
            <AgentGraph agents={live.agents} activeEdges={live.activeEdges} />
          </div>
          <figcaption className="px-2 pb-3 text-sm text-ink-soft">
            The agent working now is highlighted; dashed lines are the retry and revision loops.
            Drawn with{" "}
            <a href="https://reactflow.dev" className="underline underline-offset-2">
              React Flow
            </a>
            .
          </figcaption>
        </figure>
        <AgentList agents={live.agents} notes={live.notes} />
      </section>

      <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
        <section aria-labelledby="timeline-heading" className="rounded-sm border border-rule bg-surface p-4">
          <h2 id="timeline-heading" className="mb-3 font-mono text-xs tracking-wide text-ink-soft uppercase">
            Timeline
          </h2>
          <Timeline events={stream.events} titles={titles} />
        </section>
        <div>
          <ScoreCard before={scoreBefore} after={scoreAfter} counts={fixCounts(live)} finished={finished} />
        </div>
      </div>

      {summary && finished && <RescanActions summary={summary} slug={slug} earlierSlug={earlierSlug} />}

      {summary && slug && summary.status !== "queued" && (
        <LiveResults scanId={scanId} slug={slug} clusters={clusters} final={finished} onExpired={() => void load()} />
      )}
    </div>
  );
}

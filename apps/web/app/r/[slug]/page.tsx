import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { ResultTabs } from "@/components/results/ResultTabs";
import { CopyLink } from "@/components/scan/CopyLink";
import { Badge, type Tone } from "@/components/ui/StatusBadge";
import { ApiError } from "@/lib/errors";
import { serverCall } from "@/lib/server-api";
import type { Cluster, Report, ScanSummary } from "@/lib/types";

export const metadata: Metadata = { title: "Shared report", robots: { index: false } };

const STATUS: Record<ScanSummary["status"], { tone: Tone; word: string }> = {
  queued: { tone: "accent", word: "Queued" },
  running: { tone: "accent", word: "Running" },
  completed: { tone: "verified", word: "Completed" },
  partial: { tone: "human", word: "Partial results" },
  failed: { tone: "rejected", word: "Failed" },
};

async function load(slug: string) {
  let summary: ScanSummary;
  try {
    summary = await serverCall((api) => api.GET("/api/r/{share_slug}", { params: { path: { share_slug: slug } } }));
  } catch (error) {
    if (error instanceof ApiError && (error.status === 404 || error.status === 422)) notFound();
    throw error;
  }
  const path = { params: { path: { scan_id: summary.id } } };
  const [issues, report] = await Promise.all([
    serverCall((api) => api.GET("/api/scans/{scan_id}/issues", path), { slug }).catch(() => null),
    serverCall((api) => api.GET("/api/scans/{scan_id}/report", path), { slug }).catch(() => null),
  ]);
  return {
    summary,
    clusters: (issues?.clusters ?? []) as Cluster[],
    report: (report?.report ?? null) as Report | null,
  };
}

export default async function SharedReport({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const { summary, clusters, report } = await load(slug);
  const status = STATUS[summary.status];
  const live = summary.status === "queued" || summary.status === "running";
  let host = summary.start_url;
  try {
    host = new URL(summary.start_url).host;
  } catch {}
  return (
    <div className="mx-auto max-w-7xl px-4 py-10 sm:px-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="font-mono text-sm text-ink-soft">Accessibility report for</p>
          <h1 className="font-display text-4xl font-semibold break-all">{host}</h1>
          <div className="mt-2 flex flex-wrap items-center gap-3">
            <Badge tone={status.tone}>{status.word}</Badge>
            <span className="font-mono text-sm break-all text-ink-soft">{summary.start_url}</span>
          </div>
          <p className="mt-3 text-ink-soft">
            Scanned {new Date(summary.created_at).toLocaleDateString("en", { dateStyle: "long" })} ·
            automated score {summary.score_before ?? "–"} → {summary.score_after ?? "–"}
          </p>
        </div>
        <CopyLink slug={slug} />
      </div>
      {live && (
        <p className="mt-6 rounded-sm border border-accent/50 bg-accent-soft p-3">
          This scan is still running.{" "}
          <Link href={`/scan/${summary.id}?slug=${encodeURIComponent(slug)}`} className="underline underline-offset-4">
            Watch it live
          </Link>
          .
        </p>
      )}
      {summary.status === "failed" && summary.error && (
        <p className="mt-6 rounded-sm border border-rejected/50 bg-rejected-soft p-3">{summary.error}</p>
      )}
      <ResultTabs clusters={clusters} report={report} reportState={report ? "ready" : live ? "pending" : "unavailable"} />
    </div>
  );
}

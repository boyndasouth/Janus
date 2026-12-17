import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { ResultTabs } from "@/components/results/ResultTabs";
import { CopyLink } from "@/components/scan/CopyLink";
import { SCAN_STATUS } from "@/components/ui/scan-status";
import { Stamp } from "@/components/ui/Stamp";
import { caseNumber, FILE, SHARE } from "@/lib/copy/inspection";
import { ApiError } from "@/lib/errors";
import { serverCall } from "@/lib/server-api";
import type { Cluster, Report, ScanSummary } from "@/lib/types";

export const metadata: Metadata = { title: "Shared report", robots: { index: false } };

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
  const status = SCAN_STATUS[summary.status] ?? { ink: "ink" as const, word: summary.status };
  const live = summary.status === "queued" || summary.status === "running";
  let host = summary.start_url;
  try {
    host = new URL(summary.start_url).host;
  } catch {}
  return (
    <div className="mx-auto max-w-7xl px-4 py-10 sm:px-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="font-mono text-sm tracking-wide text-ink-soft uppercase">{SHARE.eyebrow}</p>
          <p className="mt-1 font-mono text-sm text-ink-soft">
            {FILE.caseNo} {caseNumber(summary.id, summary.created_at)}
          </p>
          <p className="mt-3 text-sm font-semibold">{FILE.premises}</p>
          <h1 className="font-display text-4xl font-extrabold break-all">{host}</h1>
          <p className="mt-1 font-mono text-sm break-all text-ink-soft">{summary.start_url}</p>
          <p className="mt-3">
            <Stamp ink={status.ink}>{status.word}</Stamp>
          </p>
          <p className="mt-3 text-ink-soft">
            {SHARE.inspected} {new Date(summary.created_at).toLocaleDateString("en", { dateStyle: "long" })} ·{" "}
            {SHARE.score(String(summary.score_before ?? "–"), String(summary.score_after ?? "–"))}
          </p>
          <p className="mt-2 max-w-2xl text-sm text-ink-soft">{SHARE.note}</p>
        </div>
        <CopyLink slug={slug} />
      </div>
      {live && (
        <p className="mt-6 border-l-4 border-ink bg-carbon p-3">
          {SHARE.running}{" "}
          <Link href={`/scan/${summary.id}?slug=${encodeURIComponent(slug)}`} className="underline underline-offset-4">
            {SHARE.watch}
          </Link>
          .
        </p>
      )}
      {summary.status === "failed" && summary.error && (
        <p className="mt-6 border-l-4 border-rejected bg-rejected-soft p-3">{summary.error}</p>
      )}
      <ResultTabs
        clusters={clusters}
        report={report}
        reportState={report ? "ready" : live ? "pending" : "unavailable"}
        inProgress={live}
        meta={{ scanId: summary.id, startUrl: summary.start_url, createdAt: summary.created_at, finishedAt: summary.finished_at }}
        slug={slug}
      />
    </div>
  );
}

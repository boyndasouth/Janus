"use client";

import Link from "next/link";
import { useState } from "react";

import { compareHref } from "@/components/scan/RescanActions";
import { SCAN_STATUS } from "@/components/ui/scan-status";
import { Stamp } from "@/components/ui/Stamp";
import { buttonClass } from "@/components/ui/button";
import { browserCall } from "@/lib/browser-api";
import { CABINET, caseNumber } from "@/lib/copy/inspection";
import type { ScanPage, ScanSummary } from "@/lib/types";

function host(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

/** One case folder: a tab with the case number and date, the premises, status and score, and the
 * links. Every link's name starts with its visible words, then names the case (WCAG 2.4.4, 2.5.3). */
function CaseFolder({ scan }: { scan: ScanSummary }) {
  const no = caseNumber(scan.id, scan.created_at);
  const status = SCAN_STATUS[scan.status] ?? { ink: "ink" as const, word: scan.status };
  const headingId = `case-${scan.id}`;
  const which = <span className="sr-only">, {no}</span>;
  return (
    <article aria-labelledby={headingId} className="folder">
      <p className="folder-tab font-mono text-sm">
        {CABINET.caseNo} {no} ·{" "}
        <time dateTime={scan.created_at}>
          {new Date(scan.created_at).toLocaleString("en", { dateStyle: "medium", timeStyle: "short" })}
        </time>
      </p>
      <div className="folder-body p-4 sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
          <h2 id={headingId} className="font-display text-xl font-bold [overflow-wrap:anywhere]">
            {host(scan.start_url)}
          </h2>
          <Stamp ink={status.ink}>{status.word}</Stamp>
        </div>
        <dl className="mt-3 grid gap-x-4 gap-y-1 text-sm sm:grid-cols-[auto_minmax(0,1fr)]">
          <dt className="font-semibold">{CABINET.premises}</dt>
          <dd className="font-mono [overflow-wrap:anywhere]">{scan.start_url}</dd>
          <dt className="font-semibold">{CABINET.score}</dt>
          <dd className="tabular-nums">
            {scan.score_before ?? "–"} → {scan.score_after ?? "–"}
          </dd>
        </dl>
        <ul className="mt-4 flex flex-wrap gap-x-5 gap-y-2 text-sm">
          <li>
            <Link href={`/scan/${scan.id}`} className="font-semibold underline underline-offset-4">
              {CABINET.open}
              {which}
            </Link>
          </li>
          <li>
            <Link href={`/r/${encodeURIComponent(scan.share_slug)}`} className="underline underline-offset-4">
              {CABINET.copy}
              {which}
            </Link>
          </li>
          {scan.rescan_of && scan.comparable && (
            <li>
              <Link
                href={compareHref({ id: scan.id, slug: null }, { id: scan.rescan_of, slug: null })}
                className="underline underline-offset-4"
              >
                {CABINET.compare}
                {which}
              </Link>
            </li>
          )}
        </ul>
      </div>
    </article>
  );
}

export function ScanHistory({ first }: { first: ScanPage }) {
  const [items, setItems] = useState(first.items);
  const [cursor, setCursor] = useState(first.next_before ?? null);
  const [state, setState] = useState<"idle" | "loading" | "error">("idle");

  async function more() {
    if (!cursor) return;
    setState("loading");
    try {
      const page = await browserCall((api) =>
        api.GET("/api/me/scans", { params: { query: { before: cursor, limit: 20 } } }),
      );
      setItems((prev) => [...prev, ...page.items]);
      setCursor(page.next_before ?? null);
      setState("idle");
    } catch {
      setState("error");
    }
  }

  if (!items.length) {
    return (
      <p className="mt-6 text-ink-soft">
        {CABINET.empty}{" "}
        <Link href="/" className="underline underline-offset-4">
          {CABINET.apply}
        </Link>
      </p>
    );
  }
  return (
    <div className="mt-8">
      <ul aria-label={CABINET.list} className="grid gap-8">
        {items.map((s) => (
          <li key={s.id}>
            <CaseFolder scan={s} />
          </li>
        ))}
      </ul>
      {cursor && (
        <button type="button" onClick={more} disabled={state === "loading"} className={buttonClass("secondary", "mt-6")}>
          {state === "loading" ? CABINET.loading : CABINET.more}
        </button>
      )}
      {state === "error" && (
        <p role="alert" className="mt-2 text-rejected">
          {CABINET.error}
        </p>
      )}
    </div>
  );
}

"use client";

import Link from "next/link";
import { useState } from "react";

import { compareHref } from "@/components/scan/RescanActions";
import { Badge, type Tone } from "@/components/ui/StatusBadge";
import { buttonClass } from "@/components/ui/button";
import { browserCall } from "@/lib/browser-api";
import type { ScanPage, ScanSummary } from "@/lib/types";

const STATUS: Record<ScanSummary["status"], { tone: Tone; word: string }> = {
  queued: { tone: "accent", word: "Queued" },
  running: { tone: "accent", word: "Running" },
  completed: { tone: "verified", word: "Completed" },
  partial: { tone: "human", word: "Partial" },
  failed: { tone: "rejected", word: "Failed" },
};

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
        No scans yet. <Link href="/" className="underline underline-offset-4">Scan a site</Link> to start your history.
      </p>
    );
  }
  return (
    <div className="mt-6 overflow-x-auto">
      <table className="w-full border-collapse text-left">
        <caption className="sr-only">Your scans, newest first</caption>
        <thead>
          <tr className="border-b border-rule-strong text-sm">
            <th scope="col" className="py-2 pr-4 font-medium">Site</th>
            <th scope="col" className="py-2 pr-4 font-medium">Status</th>
            <th scope="col" className="py-2 pr-4 font-medium">Score</th>
            <th scope="col" className="py-2 pr-4 font-medium">Date</th>
            <th scope="col" className="py-2 font-medium">Share link</th>
          </tr>
        </thead>
        <tbody>
          {items.map((s) => (
            <tr key={s.id} className="border-b border-rule align-top">
              <td className="py-3 pr-4">
                <Link href={`/scan/${s.id}`} className="font-mono text-sm break-all underline underline-offset-4">
                  {s.start_url}
                </Link>
                {s.rescan_of && s.comparable && (
                  <Link
                    href={compareHref({ id: s.id, slug: null }, { id: s.rescan_of, slug: null })}
                    className="mt-1 block text-sm underline underline-offset-4"
                  >
                    Compare with the earlier scan
                  </Link>
                )}
              </td>
              <td className="py-3 pr-4"><Badge tone={STATUS[s.status].tone}>{STATUS[s.status].word}</Badge></td>
              <td className="py-3 pr-4 tabular-nums">{s.score_before ?? "–"} → {s.score_after ?? "–"}</td>
              <td className="py-3 pr-4 text-sm whitespace-nowrap">
                <time dateTime={s.created_at}>{new Date(s.created_at).toLocaleString("en", { dateStyle: "medium", timeStyle: "short" })}</time>
              </td>
              <td className="py-3 font-mono text-sm">
                <Link href={`/r/${encodeURIComponent(s.share_slug)}`} className="underline underline-offset-4">
                  /r/{s.share_slug}
                </Link>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {cursor && (
        <button type="button" onClick={more} disabled={state === "loading"} className={buttonClass("secondary", "mt-4")}>
          {state === "loading" ? "Loading…" : "Load older scans"}
        </button>
      )}
      {state === "error" && <p role="alert" className="mt-2 text-rejected">Older scans could not be loaded. Try again.</p>}
    </div>
  );
}

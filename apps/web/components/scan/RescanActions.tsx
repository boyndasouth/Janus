"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { buttonClass } from "@/components/ui/button";
import { browserCall } from "@/lib/browser-api";
import { ApiError } from "@/lib/errors";
import type { ScanSummary } from "@/lib/types";

/** The compare page for a re-scan and the scan it repeats. Both share codes travel in the link,
 * so anyone holding it can open the comparison (owners need neither). */
export function compareHref(
  later: { id: string; slug: string | null },
  earlier: { id: string; slug: string | null },
): string {
  const query = new URLSearchParams({ with: earlier.id });
  if (later.slug) query.set("slug", later.slug);
  if (earlier.slug) query.set("with_slug", earlier.slug);
  return `/scan/${later.id}/compare?${query.toString()}`;
}

/** After a finished scan: scan the same pages again, and (on a re-scan) compare with the
 * earlier scan. */
export function RescanActions({
  summary,
  slug,
  earlierSlug,
}: {
  summary: ScanSummary;
  slug: string | null;
  earlierSlug: string | null;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (summary.status !== "completed" && summary.status !== "partial") return null;

  async function rescan() {
    setBusy(true);
    setError(null);
    try {
      const created = await browserCall((api) =>
        api.POST("/api/scans", {
          body: {
            url: summary.start_url,
            rescan_of: summary.id,
            ...(slug ? { rescan_slug: slug } : {}),
          },
        }),
      );
      const query = new URLSearchParams({ slug: created.share_slug });
      if (slug) query.set("earlier_slug", slug);
      router.push(`/scan/${created.scan_id}?${query.toString()}`);
    } catch (caught) {
      setError(
        caught instanceof ApiError ? caught.message : "The scan could not be started. Try again.",
      );
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="again-heading" className="mt-6 rounded-sm border border-rule bg-surface p-4">
      <h2 id="again-heading" className="font-mono text-xs tracking-wide text-ink-soft uppercase">
        Changed the site?
      </h2>
      <p className="mt-1 text-sm text-ink-soft">
        Scan the same pages again, then compare what the automated checks find now.
      </p>
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <button type="button" onClick={() => void rescan()} disabled={busy} className={buttonClass("secondary")}>
          {busy ? "Starting…" : "Scan again"}
        </button>
        {summary.rescan_of && summary.comparable && (
          <Link
            href={compareHref({ id: summary.id, slug }, { id: summary.rescan_of, slug: earlierSlug })}
            className={buttonClass("quiet")}
          >
            Compare with the earlier scan
          </Link>
        )}
      </div>
      {error && (
        <p role="alert" className="mt-2 text-sm text-rejected">
          {error}
        </p>
      )}
    </section>
  );
}

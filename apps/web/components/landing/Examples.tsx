import Link from "next/link";

import { ArrowIcon } from "@/components/icons";
import type { ScanSummary } from "@/lib/types";

function label(url: string): string {
  try {
    const u = new URL(url);
    const last = u.pathname.split("/").filter(Boolean).pop();
    return last ? `${u.hostname} · ${decodeURIComponent(last)}` : u.hostname;
  } catch {
    return url;
  }
}

/** Finished example scans: one click to a full result (served from the stored scan). */
export function Examples({ scans }: { scans: ScanSummary[] }) {
  if (!scans.length) return null;
  return (
    <section aria-labelledby="examples-heading" className="mt-6">
      <h2 id="examples-heading" className="text-sm font-medium text-ink-soft">
        No site in mind? Open a finished example:
      </h2>
      <ul className="mt-2 flex flex-wrap gap-2">
        {scans.map((scan) => (
          <li key={scan.id}>
            <Link
              href={`/r/${encodeURIComponent(scan.share_slug)}`}
              className="inline-flex min-h-11 items-center gap-2 rounded-full border border-rule-strong bg-surface px-4 text-sm no-underline hover:border-ink"
            >
              <span className="font-mono">{label(scan.start_url)}</span>
              {scan.score_before != null && scan.score_after != null && (
                <span className="text-ink-soft">
                  {scan.score_before} → {scan.score_after}
                </span>
              )}
              <ArrowIcon />
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

import Link from "next/link";

import { ArrowIcon } from "@/components/icons";
import type { ScanSummary } from "@/lib/types";

/** Host and last path segment on separate lines, so a long file name never shares a line. */
function parts(url: string): { host: string; name: string | null } {
  try {
    const u = new URL(url);
    const last = u.pathname.split("/").filter(Boolean).pop();
    return { host: u.hostname, name: last ? decodeURIComponent(last) : null };
  } catch {
    return { host: url, name: null };
  }
}

/** Finished example scans: one click to a full result (served from the stored scan). One full-width
 *  card per line (the hero column is narrow), the score on its own line. */
export function Examples({ scans }: { scans: ScanSummary[] }) {
  if (!scans.length) return null;
  return (
    <section aria-labelledby="examples-heading" className="mt-6">
      <h2 id="examples-heading" className="text-sm font-medium text-ink-soft">
        No site in mind? Open a finished example:
      </h2>
      <ul className="mt-2 flex flex-col gap-2">
        {scans.map((scan) => {
          const { host, name } = parts(scan.start_url);
          return (
            <li key={scan.id}>
              <Link
                href={`/r/${encodeURIComponent(scan.share_slug)}`}
                className="flex min-h-11 w-full items-center justify-between gap-3 rounded-sm border border-rule-strong bg-surface px-4 py-2.5 text-sm no-underline hover:border-ink"
              >
                <span className="flex min-w-0 flex-col">
                  <span className="font-mono [overflow-wrap:anywhere]">{name ?? host}</span>
                  <span className="text-ink-soft">
                    {name && <>{host} · </>}
                    {scan.score_before != null && scan.score_after != null && (
                      <>
                        score {scan.score_before} → {scan.score_after}
                      </>
                    )}
                  </span>
                </span>
                <ArrowIcon className="shrink-0" />
              </Link>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

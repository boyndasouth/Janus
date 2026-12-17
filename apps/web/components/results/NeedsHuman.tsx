import { Stamp } from "@/components/ui/Stamp";
import { REFERRALS, STAMPS } from "@/lib/copy/inspection";
import type { Cluster, Report } from "@/lib/types";

import { openFindings, wcagLabel } from "./labels";

/** Issues referred to a person, plus the open parts of partly corrected ones (without a report). */
export function humanItems(clusters: Cluster[]): { cluster_id: string; title: string; reason: string }[] {
  return clusters.flatMap((c) => {
    if (c.status === "needs_human") return [{ cluster_id: c.id, title: c.title, reason: c.status_reason ?? "" }];
    if (c.status !== "partly_fixed") return [];
    const open = openFindings(c.findings);
    return [
      {
        cluster_id: c.id,
        title: c.title,
        reason: open.length ? `${REFERRALS.partlyOpen} ${open.join("; ")}` : (c.status_reason ?? ""),
      },
    ];
  });
}

/** Referred to a human inspector: every issue a person must take over, then the standing
 * referrals (the manual checklist from §4 of every file). */
export function NeedsHuman({
  clusters,
  report,
  inProgress = false,
}: {
  clusters: Cluster[];
  report: Report | null;
  inProgress?: boolean;
}) {
  const items = report?.needs_human ?? humanItems(clusters);
  return (
    <div className="flex max-w-4xl flex-col gap-8">
      <section aria-labelledby="human-issues">
        <h3 id="human-issues" className="font-display text-xl font-bold">
          {REFERRALS.referrals}
        </h3>
        {items.length ? (
          <ol className="mt-3 flex flex-col gap-3">
            {items.map((i, n) => (
              <li key={i.cluster_id} className="sheet grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 rounded-sm p-3 sm:p-4">
                <span aria-hidden="true" className="font-mono text-sm text-ink-soft">
                  {String(n + 1).padStart(2, "0")}
                </span>
                <div className="flex flex-col gap-2">
                  <p className="flex flex-wrap items-center gap-x-3 gap-y-2">
                    <a href={`#issue-${i.cluster_id}`} className="font-semibold underline underline-offset-2">
                      {i.title}
                    </a>
                    <Stamp ink="ink">{STAMPS.referred}</Stamp>
                  </p>
                  {i.reason && (
                    <p className="text-sm">
                      <span className="font-semibold">{REFERRALS.why}</span> {i.reason}
                    </p>
                  )}
                </div>
              </li>
            ))}
          </ol>
        ) : (
          <p className="mt-2 text-ink-soft">{inProgress ? REFERRALS.inProgress : REFERRALS.none}</p>
        )}
      </section>
      <section aria-labelledby="human-checklist">
        <h3 id="human-checklist" className="font-display text-xl font-bold">
          {REFERRALS.standing}
        </h3>
        <p className="text-sm text-ink-soft">{REFERRALS.standingNote}</p>
        {report ? (
          <ul className="mt-3 flex flex-col gap-2">
            {report.manual_checklist.map((item) => (
              <li key={item.id}>
                <span className="font-semibold">{item.title}</span>{" "}
                <span className="text-sm text-ink-soft">({wcagLabel(item.wcag_sc)})</span>
                <p className="text-sm">{item.why}</p>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-2 text-ink-soft">{REFERRALS.standingLater}</p>
        )}
      </section>
    </div>
  );
}

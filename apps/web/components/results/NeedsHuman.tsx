import type { Cluster, Report } from "@/lib/types";

import { openFindings, wcagLabel } from "./labels";

/** Issues routed to a person, plus the open parts of partly fixed ones (without a report). */
export function humanItems(clusters: Cluster[]): { cluster_id: string; title: string; reason: string }[] {
  return clusters.flatMap((c) => {
    if (c.status === "needs_human") return [{ cluster_id: c.id, title: c.title, reason: c.status_reason ?? "" }];
    if (c.status !== "partly_fixed") return [];
    const open = openFindings(c.findings);
    return [{ cluster_id: c.id, title: c.title, reason: open.length ? `Partly fixed; still open: ${open.join("; ")}` : c.status_reason ?? "" }];
  });
}

/** Everything a person still has to do: issues routed to a human, plus the manual checklist. */
export function NeedsHuman({ clusters, report }: { clusters: Cluster[]; report: Report | null }) {
  const items = report?.needs_human ?? humanItems(clusters);
  return (
    <div className="flex max-w-4xl flex-col gap-6">
      <section aria-labelledby="human-issues">
        <h3 id="human-issues" className="font-display text-xl font-semibold">Issues for a person</h3>
        {items.length ? (
          <ul className="mt-2 flex flex-col gap-3">
            {items.map((i) => (
              <li key={i.cluster_id} className="rounded-sm border border-human/40 bg-human-soft p-3">
                <p className="font-medium">
                  <a href={`#issue-${i.cluster_id}`} className="underline underline-offset-2">{i.title}</a>
                </p>
                {i.reason && <p className="text-sm">{i.reason}</p>}
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-2 text-ink-soft">No issue was routed to a person in this scan.</p>
        )}
      </section>
      <section aria-labelledby="human-checklist">
        <h3 id="human-checklist" className="font-display text-xl font-semibold">Always check by hand</h3>
        {report ? (
          <ul className="mt-2 flex flex-col gap-2">
            {report.manual_checklist.map((item) => (
              <li key={item.id}>
                <span className="font-medium">{item.title}</span>{" "}
                <span className="text-sm text-ink-soft">({wcagLabel(item.wcag_sc)})</span>
                <p className="text-sm">{item.why}</p>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-2 text-ink-soft">The checklist appears with the report when the scan finishes.</p>
        )}
      </section>
    </div>
  );
}

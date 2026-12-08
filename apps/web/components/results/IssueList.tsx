import { Badge } from "@/components/ui/StatusBadge";
import type { Cluster } from "@/lib/types";

import { clusterStatus, FINDING_STATUS, IMPACT_ORDER, pagePath, wcagLabel } from "./labels";

/** One line per finding of a partly fixed issue: which part the fix covered, which is open. */
function Findings({ id, findings }: { id: string; findings: Cluster["findings"] }) {
  return (
    <div className="mt-3 border-t border-rule pt-2">
      <p id={`findings-${id}`} className="text-sm font-medium">Findings in this issue</p>
      <ul aria-labelledby={`findings-${id}`} className="mt-1 flex flex-col gap-1 text-sm">
        {findings.map((f) => {
          const s = FINDING_STATUS[f.status] ?? { tone: "neutral" as const, word: f.status };
          return (
            <li key={f.evidence_id} className="flex flex-wrap items-baseline gap-2">
              <Badge tone={s.tone}>{s.word}</Badge>
              <span className="font-mono text-xs">{f.kind}</span>
              {f.reason && <span className="text-ink-soft">{f.reason}</span>}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function byPriority(a: Cluster, b: Cluster): number {
  const pa = a.priority ?? 99;
  const pb = b.priority ?? 99;
  if (pa !== pb) return pa - pb;
  return IMPACT_ORDER.indexOf(a.impact ?? "minor") - IMPACT_ORDER.indexOf(b.impact ?? "minor");
}

export function IssueList({ clusters }: { clusters: Cluster[] }) {
  if (!clusters.length) {
    return <p className="text-ink-soft">No issues were found by the automated checks on the audited pages.</p>;
  }
  return (
    <ul className="grid gap-4 md:grid-cols-2">
      {[...clusters].sort(byPriority).map((c) => {
        const status = clusterStatus(c.status);
        return (
          <li key={c.id} id={`issue-${c.id}`} tabIndex={-1} className="scroll-mt-24 rounded-sm border border-rule bg-surface p-4">
            <article aria-labelledby={`issue-title-${c.id}`}>
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone={status.tone}>{status.word}</Badge>
                {c.impact && <span className="font-mono text-xs tracking-wide text-ink-soft uppercase">{c.impact}</span>}
              </div>
              <h3 id={`issue-title-${c.id}`} className="mt-2 font-display text-xl font-semibold">
                {c.title}
              </h3>
              {c.root_cause && <p className="mt-1 text-ink-soft">{c.root_cause}</p>}
              <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
                <dt className="text-ink-soft">Criterion</dt>
                <dd>{wcagLabel(c.wcag_sc)}</dd>
                <dt className="text-ink-soft">Pages</dt>
                <dd>
                  {c.page_count} ({c.pages.map(pagePath).join(", ")})
                </dd>
                <dt className="text-ink-soft">Found by</dt>
                <dd>{c.source_agents.replace(/_/g, " ")}</dd>
                {c.selectors.length > 0 && (
                  <>
                    <dt className="text-ink-soft">Elements</dt>
                    <dd className="font-mono text-xs break-all">{c.selectors.slice(0, 4).join("  ")}{c.selectors.length > 4 ? ` +${c.selectors.length - 4} more` : ""}</dd>
                  </>
                )}
              </dl>
              {c.status_reason && c.status !== "fixed_verified" && (
                <p className="mt-3 border-t border-rule pt-2 text-sm">{c.status_reason}</p>
              )}
              {c.status === "partly_fixed" && c.findings.length > 0 && <Findings id={c.id} findings={c.findings} />}
            </article>
          </li>
        );
      })}
    </ul>
  );
}

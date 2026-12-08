import { Badge } from "@/components/ui/StatusBadge";
import type { Cluster, PatchEdit, Proposal } from "@/lib/types";

import { AttrChangeView, DiffView } from "./DiffView";
import { Evidence } from "./Evidence";
import { checkLabel, clusterStatus, VERDICT, wcagLabel } from "./labels";

function EditView({ edit, n }: { edit: PatchEdit; n: number }) {
  const caption = `Edit ${n} · page ${edit.page_index + 1} · ${edit.selector}`;
  if (edit.kind === "html" && edit.after_html != null) {
    return <DiffView caption={caption} before={edit.before_html} after={edit.after_html} />;
  }
  return (
    <AttrChangeView
      caption={caption}
      before={edit.before_html}
      set={(edit.set ?? {}) as Record<string, string>}
      remove={edit.remove}
    />
  );
}

function ProposalView({ proposal, onExpired }: { proposal: Proposal; onExpired?: () => void }) {
  const v = proposal.verification;
  const verdict = v ? VERDICT[v.status] : { tone: "neutral" as const, word: "Not verified yet" };
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={verdict.tone}>{verdict.word}</Badge>
        <span className="text-sm text-ink-soft">
          Attempt {proposal.attempt} · {proposal.patch_type} change
          {v && ` · violations ${v.violations_before} → ${v.violations_after}`}
        </span>
      </div>
      {proposal.rationale && <p>{proposal.rationale}</p>}
      {proposal.edits.map((edit, n) => (
        <EditView key={`${edit.selector}-${n}`} edit={edit} n={n + 1} />
      ))}
      {proposal.css && (
        <div>
          <p className="font-mono text-xs text-ink-soft">Added CSS</p>
          <pre className="mt-1 overflow-x-auto rounded-sm border border-rule bg-paper p-3 font-mono text-[13px]">
            <code>{proposal.css}</code>
          </pre>
        </div>
      )}
      {v && (
        <div className="text-sm">
          {v.reason && <p><span className="font-medium">Verifier: </span>{v.reason}</p>}
          {v.checks.length > 0 && (
            <table className="mt-2 w-full border-collapse">
              <caption className="pb-1 text-left text-ink-soft">Checks re-run in the browser</caption>
              <thead>
                <tr className="text-left">
                  <th scope="col" className="border-b border-rule py-1 pr-3 font-medium">Check</th>
                  <th scope="col" className="border-b border-rule py-1 pr-3 font-medium">Before</th>
                  <th scope="col" className="border-b border-rule py-1 pr-3 font-medium">After</th>
                </tr>
              </thead>
              <tbody>
                {v.checks.map((c, n) => (
                  <tr key={n}>
                    <td className="py-1 pr-3 font-mono text-xs">{checkLabel(c.check)}{!c.determinate && " (undetermined)"}</td>
                    <td className="py-1 pr-3 tabular-nums">{c.before}</td>
                    <td className="py-1 pr-3 tabular-nums">{c.after}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {v.new_violations.length > 0 && (
            <div className="mt-2">
              <p className="font-medium">New problems the fix caused</p>
              <ul className="list-disc pl-5">
                {v.new_violations.map((nv, n) => (
                  <li key={n}><span className="font-mono text-xs">{nv.kind}</span> on <span className="font-mono text-xs">{nv.target}</span></li>
                ))}
              </ul>
            </div>
          )}
          <Evidence urls={v.evidence_urls} onExpired={onExpired} />
        </div>
      )}
    </div>
  );
}

/** Every attempted fix, latest attempt first, with the verifier's verdict and evidence. */
export function FixList({ clusters, onExpired }: { clusters: Cluster[]; onExpired?: () => void }) {
  const fixed = clusters.filter((c) => c.proposals.length > 0);
  if (!fixed.length) {
    return <p className="text-ink-soft">No fixes were attempted in this scan. The Issues and Needs a human tabs say why.</p>;
  }
  return (
    <ul className="flex flex-col gap-6">
      {fixed.map((c) => {
        const [latest, ...earlier] = [...c.proposals].sort((a, b) => b.attempt - a.attempt);
        return (
          <li key={c.id} className="rounded-sm border border-rule bg-surface p-4">
            <article aria-labelledby={`fix-title-${c.id}`}>
              <h3 id={`fix-title-${c.id}`} className="font-display text-xl font-semibold">{c.title}</h3>
              <p className="text-sm text-ink-soft">{wcagLabel(latest!.wcag_sc.length ? latest!.wcag_sc : c.wcag_sc)}</p>
              {latest!.verification?.status === "verified" && c.status !== "fixed_verified" && c.status_reason && (
                <p className="mt-2 rounded-sm border border-human/40 bg-human-soft p-2 text-sm">
                  <span className="font-medium">Issue: {clusterStatus(c.status).word}. </span>
                  {c.status_reason}
                </p>
              )}
              <div className="mt-3">
                <ProposalView proposal={latest!} onExpired={onExpired} />
              </div>
              {earlier.length > 0 && (
                <details className="mt-4 border-t border-rule pt-3">
                  <summary className="cursor-pointer text-sm font-medium">
                    {earlier.length} earlier {earlier.length === 1 ? "attempt" : "attempts"} (rejected and retried)
                  </summary>
                  <div className="mt-3 flex flex-col gap-6">
                    {earlier.map((p) => <ProposalView key={p.id} proposal={p} onExpired={onExpired} />)}
                  </div>
                </details>
              )}
            </article>
          </li>
        );
      })}
    </ul>
  );
}

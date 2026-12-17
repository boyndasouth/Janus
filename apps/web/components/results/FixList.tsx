import { Stamp, TONE_INK } from "@/components/ui/Stamp";
import { NOTICE, TAG } from "@/lib/copy/inspection";
import type { Cluster, PatchEdit, Proposal } from "@/lib/types";

import { AttrChangeView, DiffView } from "./DiffView";
import { Evidence } from "./Evidence";
import { checkLabel, checkState, clusterStatus, NOT_VERIFIED, tagNo, tagNumbers, VERDICT, wcagLabel } from "./labels";

function EditView({ edit, n }: { edit: PatchEdit; n: number }) {
  const caption = `${NOTICE.edit} ${n} · ${NOTICE.page} ${edit.page_index + 1} · ${edit.selector}`;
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

/** Decorative mark per checklist state; the state itself is always the word beside it. */
const CHECK_MARK: Record<string, string> = {
  [NOTICE.cleared]: "✓",
  [NOTICE.reduced]: "↓",
  [NOTICE.notCleared]: "✗",
  [NOTICE.undetermined]: "?",
};

/** One attempt: its stamp, the edits as Condition found | Correction made, the re-inspection
 * checklist in words, the verifier's note, new problems and the photographic evidence. */
function AttemptView({ proposal, onExpired }: { proposal: Proposal; onExpired?: () => void }) {
  const v = proposal.verification;
  const verdict = v ? VERDICT[v.status] : NOT_VERIFIED;
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <Stamp ink={TONE_INK[verdict.tone]}>{verdict.word}</Stamp>
        <span className="font-mono text-sm text-ink-soft">
          {NOTICE.attempt} {proposal.attempt} · {NOTICE.change(proposal.patch_type)}
        </span>
      </div>
      {proposal.rationale && <p>{proposal.rationale}</p>}
      {proposal.edits.map((edit, n) => (
        <EditView key={`${edit.selector}-${n}`} edit={edit} n={n + 1} />
      ))}
      {proposal.css && (
        <div>
          <p className="font-mono text-sm text-ink-soft">{NOTICE.addedCss}</p>
          <pre className="carbon mt-1 overflow-x-auto border border-rule-strong p-3 font-mono text-sm">
            <code>{proposal.css}</code>
          </pre>
        </div>
      )}
      {v && (
        <div className="flex flex-col gap-3 text-sm">
          {v.checks.length > 0 && (
            // a div, not a section: one region landmark per attempt would repeat the same name
            <div>
              <h4 id={`checklist-${proposal.id}`} className="font-display text-base font-bold">
                {NOTICE.checklist}
              </h4>
              <ul aria-labelledby={`checklist-${proposal.id}`} className="mt-1 flex flex-col gap-1">
                {v.checks.map((c, n) => {
                  const state = checkState(c);
                  return (
                    <li key={n} className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-2">
                      <span aria-hidden="true" className="w-4 font-mono">
                        {CHECK_MARK[state.word] ?? "·"}
                      </span>
                      <span>
                        <span className="font-mono">{checkLabel(c.check)}</span>
                        {": "}
                        <span className="font-semibold">{state.word}</span>
                        {state.counts && <span className="tabular-nums text-ink-soft"> ({state.counts})</span>}
                      </span>
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
          {v.reason && (
            <p>
              <span className="font-semibold">{NOTICE.verifierNote}: </span>
              {v.reason}
            </p>
          )}
          {v.new_violations.length > 0 && (
            <div>
              <p className="font-semibold">{NOTICE.newProblems}</p>
              <ul className="list-disc pl-5">
                {v.new_violations.map((nv, n) => (
                  <li key={n}>
                    <span className="font-mono">{nv.kind}</span> on <span className="font-mono">{nv.target}</span>
                  </li>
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

/** Every attempted correction as a notice (Form JNS-7), latest attempt first. */
export function FixList({ clusters, onExpired }: { clusters: Cluster[]; onExpired?: () => void }) {
  const fixed = clusters.filter((c) => c.proposals.length > 0);
  if (!fixed.length) {
    return <p className="text-ink-soft">{NOTICE.none}</p>;
  }
  const numbers = tagNumbers(clusters);
  return (
    <ul className="flex flex-col gap-8">
      {fixed.map((c) => {
        const [latest, ...earlier] = [...c.proposals].sort((a, b) => b.attempt - a.attempt);
        const no = tagNo(numbers.get(c.id));
        return (
          <li key={c.id} className="sheet rounded-sm">
            <article aria-labelledby={`fix-title-${c.id}`}>
              <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b-2 border-ink px-4 py-2.5 sm:px-5">
                <p className="font-display text-sm font-extrabold tracking-wide uppercase">
                  {NOTICE.title} <span className="font-mono font-normal normal-case text-ink-soft">· {NOTICE.formNumber}</span>
                </p>
                {no && (
                  <p className="font-mono text-sm text-ink-soft">
                    <a href={`#issue-${c.id}`}>
                      {TAG.tagNo} {no}
                    </a>
                  </p>
                )}
              </div>
              <div className="px-4 py-4 sm:px-5">
                <h3 id={`fix-title-${c.id}`} className="font-display text-xl font-bold">
                  {c.title}
                </h3>
                <p className="text-sm text-ink-soft">{wcagLabel(latest!.wcag_sc.length ? latest!.wcag_sc : c.wcag_sc)}</p>
                {latest!.verification?.status === "verified" && c.status !== "fixed_verified" && c.status_reason && (
                  <p className="mt-3 border-l-4 border-ink bg-carbon p-2 pl-3 text-sm">
                    <span className="font-semibold">Issue: {clusterStatus(c.status).word}. </span>
                    {c.status_reason}
                  </p>
                )}
                <div className="mt-4">
                  <AttemptView proposal={latest!} onExpired={onExpired} />
                </div>
                {earlier.length > 0 && (
                  <details className="mt-5 border-t border-rule-strong pt-3">
                    <summary className="cursor-pointer text-sm font-semibold">{NOTICE.earlier(earlier.length)}</summary>
                    <div className="mt-4 flex flex-col gap-8">
                      {earlier.map((p) => (
                        <AttemptView key={p.id} proposal={p} onExpired={onExpired} />
                      ))}
                    </div>
                  </details>
                )}
              </div>
            </article>
          </li>
        );
      })}
    </ul>
  );
}

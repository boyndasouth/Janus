import { Stamp } from "@/components/ui/Stamp";
import { TAG } from "@/lib/copy/inspection";
import type { Cluster } from "@/lib/types";

import { clusterStatus, FINDING_STATUS, pagePath, wcagLabel } from "./labels";

/** The punched hole and its string: decoration only. */
function Eyelet() {
  return (
    <svg
      aria-hidden="true"
      focusable="false"
      className="tag-eyelet"
      width="64"
      height="44"
      viewBox="0 0 64 44"
      fill="none"
    >
      <path d="M32 36 C 30 22, 46 18, 40 2" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      <circle cx="32" cy="36" r="6.5" fill="var(--paper)" stroke="currentColor" strokeWidth="2.5" />
    </svg>
  );
}

/** One line per finding of a partly fixed issue: which part held, which is still open. */
function Findings({ id, findings }: { id: string; findings: Cluster["findings"] }) {
  return (
    <div className="mt-3 border-t border-rule pt-2">
      <p id={`findings-${id}`} className="text-sm font-semibold">{TAG.findings}</p>
      <ul aria-labelledby={`findings-${id}`} className="mt-2 flex flex-col gap-2 text-sm">
        {findings.map((f) => {
          const s = FINDING_STATUS[f.status] ?? { tone: "neutral" as const, word: f.status };
          return (
            <li key={f.evidence_id} className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
              <Stamp tone={s.tone}>{s.word}</Stamp>
              <span className="font-mono text-sm">{f.kind}</span>
              {f.reason && <span className="text-ink-soft">{f.reason}</span>}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function capitalize(word: string): string {
  return word.charAt(0).toUpperCase() + word.slice(1);
}

/** A violation tag: a hang tag for one issue, with its stamp, code section and evidence. */
export function ViolationTag({ cluster: c, number }: { cluster: Cluster; number: number }) {
  const status = clusterStatus(c.status);
  const tagNo = String(number).padStart(2, "0");
  return (
    <li id={`issue-${c.id}`} tabIndex={-1} className="tag scroll-mt-24">
      <Eyelet />
      <article aria-labelledby={`issue-title-${c.id}`}>
        <p className="font-mono text-sm text-ink-soft">
          {TAG.tagNo} {tagNo}
        </p>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <Stamp tone={status.tone}>{status.word}</Stamp>
          {status.also && <Stamp tone={status.also.tone}>{status.also.word}</Stamp>}
        </div>
        <h3 id={`issue-title-${c.id}`} className="mt-3 font-display text-xl font-bold">
          {c.title}
        </h3>
        {c.root_cause && <p className="mt-1 text-ink-soft">{c.root_cause}</p>}
        <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
          <dt className="font-semibold">{TAG.codeSection}</dt>
          <dd>{wcagLabel(c.wcag_sc)}</dd>
          <dt className="font-semibold">{TAG.location}</dt>
          <dd>
            {c.page_count} {c.page_count === 1 ? "page" : "pages"} ({c.pages.map(pagePath).join(", ")})
          </dd>
          {c.selectors.length > 0 && (
            <>
              <dt className="font-semibold">{TAG.evidence}</dt>
              <dd className="font-mono break-all">
                {c.selectors.slice(0, 4).join("  ")}
                {c.selectors.length > 4 ? ` +${c.selectors.length - 4} more` : ""}
              </dd>
            </>
          )}
          {c.impact && (
            <>
              <dt className="font-semibold">{TAG.severity}</dt>
              <dd>{capitalize(c.impact)}</dd>
            </>
          )}
          <dt className="font-semibold">{TAG.foundBy}</dt>
          <dd>{c.source_agents.replace(/_/g, " ")}</dd>
        </dl>
        {c.status_reason && c.status !== "fixed_verified" && (
          <p className="mt-3 border-t border-rule pt-2 text-sm">
            <span className="font-semibold">{TAG.statusNote}: </span>
            {c.status_reason}
          </p>
        )}
        {c.status === "partly_fixed" && c.findings.length > 0 && <Findings id={c.id} findings={c.findings} />}
      </article>
    </li>
  );
}

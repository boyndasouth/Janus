import { Badge } from "@/components/ui/StatusBadge";
import type { Report } from "@/lib/types";

import { clusterStatus, FINDING_STATUS, pagePath, wcagLabel } from "./labels";

type Claim = Report["summary"][number];

function Refs({ refs, titles }: { refs: string[]; titles: Record<string, string> }) {
  const issues = refs.filter((r) => titles[r]);
  if (!issues.length) return null;
  return (
    <span className="ml-1 text-sm whitespace-nowrap">
      {issues.map((r) => (
        <a key={r} href={`#issue-${r}`} className="ml-1 font-mono text-xs text-accent underline underline-offset-2">
          [{r}]<span className="sr-only"> issue: {titles[r]}</span>
        </a>
      ))}
    </span>
  );
}

function Claims({ claims, titles }: { claims: Claim[]; titles: Record<string, string> }) {
  return (
    <ul className="flex flex-col gap-2">
      {claims.map((c, n) => (
        <li key={n}>
          {c.text}
          <Refs refs={c.refs} titles={titles} />
        </li>
      ))}
    </ul>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="border-t border-rule pt-4">
      <h3 className="font-display text-xl font-semibold">{title}</h3>
      <div className="mt-2">{children}</div>
    </section>
  );
}

/** The report, as stored (built by code; AI wording passed the honesty gate, or was withheld). */
export function ReportView({ report }: { report: Report }) {
  const titles = Object.fromEntries(report.issues.map((i) => [i.cluster_id, i.title]));
  return (
    <article aria-label="Report" className="flex max-w-4xl flex-col gap-5">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={report.origin === "ai" ? "accent" : "neutral"}>
          {report.origin === "ai" ? "Written with AI, checked by code" : "Written from templates"}
        </Badge>
        {report.origin_note && <span className="text-sm text-ink-soft">{report.origin_note}</span>}
      </div>
      {report.ai_banner && (
        <p className="rounded-sm border border-human/50 bg-human-soft p-3">{report.ai_banner}</p>
      )}
      {report.partial_reason && (
        <p className="rounded-sm border border-human/50 bg-human-soft p-3">
          These results are partial: {report.partial_reason}.
        </p>
      )}

      <Section title="Summary">
        <Claims claims={report.summary} titles={titles} />
        <p className="mt-3 text-sm text-ink-soft">
          Score {report.score_before ?? "–"} → {report.score_after ?? "–"} ({report.score_method})
          {report.score_note ? `. ${report.score_note}` : ""}
        </p>
      </Section>

      <Section title="Issues">
        <ul className="flex flex-col gap-3">
          {report.issues.map((i) => {
            const status = clusterStatus(i.status);
            return (
              <li key={i.cluster_id}>
                <p className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{i.title}</span>
                  <Badge tone={status.tone}>{status.word}</Badge>
                  <span className="text-sm text-ink-soft">{wcagLabel(i.wcag_sc)} · {i.impact}</span>
                </p>
                <p className="mt-1">{i.explanation}</p>
                {i.reason && i.status !== "fixed_verified" && <p className="text-sm text-ink-soft">{i.reason}</p>}
                {i.status === "partly_fixed" && i.findings.length > 0 && (
                  <ul className="mt-1 list-disc pl-5 text-sm">
                    {i.findings.map((f, n) => (
                      <li key={n}>
                        <span className="font-mono text-xs">{f.kind}</span>: {(FINDING_STATUS[f.status] ?? { word: f.status }).word.toLowerCase()}
                        {f.reason && f.status !== "verified" ? ` (${f.reason})` : ""}
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            );
          })}
        </ul>
      </Section>

      {report.verified_fixes.length > 0 && (
        <Section title="Verified fixes">
          <ul className="list-disc pl-5">
            {report.verified_fixes.map((f) => (
              <li key={f.fix_id}>
                {titles[f.cluster_id] ?? f.cluster_id}: {f.patch_type} change, {f.attempts}{" "}
                {f.attempts === 1 ? "attempt" : "attempts"}; re-checked with {f.checks.join(", ") || "browser checks"}.
                {f.still_open.length > 0 && ` Still open for a person: ${f.still_open.join("; ")}.`}
              </li>
            ))}
          </ul>
        </Section>
      )}

      {report.next_steps.length > 0 && (
        <Section title="Next steps">
          <Claims claims={report.next_steps} titles={titles} />
        </Section>
      )}

      <Section title="Pages">
        <ul className="list-disc pl-5 font-mono text-sm">
          {report.pages_audited.map((p) => <li key={p}>{pagePath(p)}</li>)}
        </ul>
        {report.pages_not_audited.length > 0 && (
          <>
            <p className="mt-2 font-medium">Not audited</p>
            <ul className="list-disc pl-5 text-sm">
              {report.pages_not_audited.map((p) => (
                <li key={p.url}><span className="font-mono">{pagePath(p.url)}</span>: {p.reason}</li>
              ))}
            </ul>
          </>
        )}
      </Section>

      <Section title="What automated testing cannot tell you">
        <ul className="flex flex-col gap-2">
          {report.manual_checklist.map((item) => (
            <li key={item.id}>
              <span className="font-medium">{item.title}</span>{" "}
              <span className="text-sm text-ink-soft">({wcagLabel(item.wcag_sc)})</span>
              <p className="text-sm">{item.why}</p>
            </li>
          ))}
        </ul>
      </Section>

      <Section title="Honesty check">
        <p>
          {report.critic.ran
            ? report.critic.violations.length
              ? `The Honesty Critic flagged ${report.critic.violations.length} claim(s)${report.critic.revised ? "; the report was revised" : ""}${report.critic.dropped.length ? ` and ${report.critic.dropped.length} claim(s) were dropped` : ""}.`
              : "The Honesty Critic found no claim that goes beyond the data."
            : "The Honesty Critic did not run; code checks for wording and numbers still applied."}
          {report.critic.note ? ` ${report.critic.note}` : ""}
        </p>
      </Section>

      <p className="rounded-sm border border-rule bg-sunken p-3 text-sm">{report.disclaimer}</p>
    </article>
  );
}

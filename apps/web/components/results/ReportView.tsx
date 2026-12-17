import type { ReactNode } from "react";

import { Stamp, TONE_INK } from "@/components/ui/Stamp";
import { caseNumber, FILE } from "@/lib/copy/inspection";
import type { Report } from "@/lib/types";

import { CertificateWithheld } from "./CertificateWithheld";
import { clusterStatus, FINDING_STATUS, pagePath, wcagLabel } from "./labels";

type Claim = Report["summary"][number];

/** What the cover sheet knows about the visit (the report itself carries no scan metadata). */
export type FileMeta = { scanId: string; startUrl: string; createdAt: string; finishedAt?: string | null };

const day = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleDateString("en", { day: "numeric", month: "short", year: "numeric" }) : "–";

function host(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

function Refs({ refs, titles }: { refs: string[]; titles: Record<string, string> }) {
  const issues = refs.filter((r) => titles[r]);
  if (!issues.length) return null;
  return (
    <span className="ml-1 text-sm whitespace-nowrap">
      {issues.map((r) => (
        <a key={r} href={`#issue-${r}`} className="ml-1 font-mono text-sm text-accent underline underline-offset-2">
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

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="border-t border-rule-strong pt-4">
      <h3 className="font-display text-xl font-bold">{title}</h3>
      <div className="mt-2">{children}</div>
    </section>
  );
}

/** Cover sheet + the certificate, shared by the full file and the pending/unavailable states. */
export function FileCover({ meta, referred, children }: { meta?: FileMeta; referred: number | null; children?: ReactNode }) {
  return (
    <div className="flex flex-col gap-5">
      <div className="sheet rounded-sm">
        <p className="border-b-2 border-ink px-4 py-2.5 font-display text-sm font-extrabold tracking-wide uppercase sm:px-5">
          {FILE.title}
        </p>
        {meta && (
          <dl className="grid gap-x-6 gap-y-2 px-4 py-3 text-sm sm:grid-cols-2 sm:px-5 lg:grid-cols-4">
            {[
              [FILE.caseNo, caseNumber(meta.scanId, meta.createdAt)],
              [FILE.premises, host(meta.startUrl)],
              [FILE.inspected, day(meta.createdAt)],
              [FILE.filed, day(meta.finishedAt)],
            ].map(([term, value]) => (
              <div key={term}>
                <dt className="text-ink-soft">{term}</dt>
                <dd className="font-mono break-all">{value}</dd>
              </div>
            ))}
          </dl>
        )}
      </div>
      <CertificateWithheld referred={referred} />
      {children}
    </div>
  );
}

/** The inspector's file, as stored (built by code; AI wording passed the honesty gate, or was
 * withheld). Every file carries the withheld certificate, whatever it says below the line. */
export function ReportView({ report, meta }: { report: Report; meta?: FileMeta }) {
  const titles = Object.fromEntries(report.issues.map((i) => [i.cluster_id, i.title]));
  return (
    <article aria-label={FILE.title} className="flex max-w-4xl flex-col gap-5">
      <FileCover meta={meta} referred={report.needs_human.length} />

      <div aria-hidden="true" className="flex items-center gap-3 font-mono text-sm text-ink-soft">
        <span className="h-px flex-1 bg-rule-strong" />
        {FILE.belowLine}
        <span className="h-px flex-1 bg-rule-strong" />
      </div>

      {report.ai_banner && <p className="border-l-4 border-ink bg-carbon p-3">{report.ai_banner}</p>}
      {report.partial_reason && (
        <p className="border-l-4 border-ink bg-carbon p-3">
          {FILE.partial} {report.partial_reason}.
        </p>
      )}

      <Section title={report.origin === "ai" ? FILE.narrativeAi : FILE.narrativeTemplate}>
        <p className="mb-3 text-sm text-ink-soft">
          {report.origin === "ai" ? FILE.machineDrafted : FILE.standard}
          {report.origin_note ? ` ${report.origin_note}` : ""}
        </p>
        <Claims claims={report.summary} titles={titles} />
        <p className="mt-3 text-sm text-ink-soft">
          {FILE.scoreLine(String(report.score_before ?? "–"), String(report.score_after ?? "–"), report.score_method)}
          {report.score_note ? `. ${report.score_note}` : ""}
        </p>
      </Section>

      <Section title={FILE.violations}>
        <ul className="flex flex-col gap-4">
          {report.issues.map((i) => {
            const status = clusterStatus(i.status);
            return (
              <li key={i.cluster_id}>
                <p className="flex flex-wrap items-center gap-x-3 gap-y-2">
                  <span className="font-semibold">{i.title}</span>
                  <Stamp ink={TONE_INK[status.tone]}>{status.word}</Stamp>
                  {status.also && <Stamp ink={TONE_INK[status.also.tone]}>{status.also.word}</Stamp>}
                  <span className="text-sm text-ink-soft">
                    {wcagLabel(i.wcag_sc)} · {i.impact}
                  </span>
                </p>
                <p className="mt-1">{i.explanation}</p>
                {i.reason && i.status !== "fixed_verified" && <p className="text-sm text-ink-soft">{i.reason}</p>}
                {i.status === "partly_fixed" && i.findings.length > 0 && (
                  <ul className="mt-1 list-disc pl-5 text-sm">
                    {i.findings.map((f, n) => (
                      <li key={n}>
                        <span className="font-mono">{f.kind}</span>: {(FINDING_STATUS[f.status] ?? { word: f.status }).word.toLowerCase()}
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
        <Section title={FILE.held}>
          <ul className="list-disc pl-5">
            {report.verified_fixes.map((f) => (
              <li key={f.fix_id}>
                {titles[f.cluster_id] ?? f.cluster_id}: {f.patch_type} change, {FILE.attempts(f.attempts)};{" "}
                {FILE.recheckedWith} {f.checks.join(", ") || FILE.browserChecks}.
                {f.still_open.length > 0 && ` ${FILE.stillOpen} ${f.still_open.join("; ")}.`}
              </li>
            ))}
          </ul>
        </Section>
      )}

      {report.next_steps.length > 0 && (
        <Section title={FILE.nextSteps}>
          <Claims claims={report.next_steps} titles={titles} />
        </Section>
      )}

      <Section title={FILE.rooms}>
        <ul className="list-disc pl-5 font-mono text-sm">
          {report.pages_audited.map((p) => (
            <li key={p}>{pagePath(p)}</li>
          ))}
        </ul>
        {report.pages_not_audited.length > 0 && (
          <>
            <p className="mt-2 font-semibold">{FILE.roomsNot}</p>
            <ul className="list-disc pl-5 text-sm">
              {report.pages_not_audited.map((p) => (
                <li key={p.url}>
                  <span className="font-mono">{pagePath(p.url)}</span>: {p.reason}
                </li>
              ))}
            </ul>
          </>
        )}
      </Section>

      <Section title={FILE.section4}>
        <ul className="flex flex-col gap-2">
          {report.manual_checklist.map((item) => (
            <li key={item.id}>
              <span className="font-semibold">{item.title}</span>{" "}
              <span className="text-sm text-ink-soft">({wcagLabel(item.wcag_sc)})</span>
              <p className="text-sm">{item.why}</p>
            </li>
          ))}
        </ul>
      </Section>

      <Section title={FILE.honesty}>
        <p>
          {report.critic.ran
            ? report.critic.violations.length
              ? `The Honesty Critic flagged ${report.critic.violations.length} claim(s)${report.critic.revised ? "; the report was revised" : ""}${report.critic.dropped.length ? ` and ${report.critic.dropped.length} claim(s) were dropped` : ""}.`
              : FILE.criticClean
            : FILE.criticOff}
          {report.critic.note ? ` ${report.critic.note}` : ""}
        </p>
      </Section>

      <p className="border border-rule-strong bg-cabinet p-3 text-sm">{report.disclaimer}</p>
    </article>
  );
}

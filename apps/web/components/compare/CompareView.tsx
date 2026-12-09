/** What changed between two scans of the same site (GET /api/scans/{id}/compare).
 *
 * Wording rule: a finding missing from the later scan is "no longer detected" (the site changed),
 * never "fixed": Janus's suggested fixes are proposals and are never applied to the site. */
import type { ReactNode } from "react";

import { Badge, type Tone } from "@/components/ui/StatusBadge";
import type { ComparedFinding, ComparedPage, CompareResponse, FindingChanges } from "@/lib/types";

const SOURCE: Record<string, string> = {
  axe: "axe-core",
  keyboard: "keyboard walk",
  aria: "accessibility tree",
  vision: "image review (AI)",
};

const PAGE_STATE: Record<ComparedPage["earlier"], string> = {
  audited: "audited",
  not_audited: "not audited",
  absent: "not part of the scan",
};

function when(iso: string): string {
  return new Date(iso).toLocaleString("en", { dateStyle: "medium", timeStyle: "short" });
}

function path(url: string): string {
  try {
    const u = new URL(url);
    return u.pathname + u.search || "/";
  } catch {
    return url;
  }
}

const NONE = { no_longer_detected: 0, new: 0, still_detected: 0 };

/** The API always sends counts; the schema marks them optional because they have a default. */
function countsOf(changes: FindingChanges) {
  return changes.counts ?? NONE;
}

function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

function FindingItem({ finding }: { finding: ComparedFinding }) {
  const wcag = finding.wcag_sc.length ? `WCAG ${finding.wcag_sc.join(", ")}` : "best practice";
  return (
    <li className="border-b border-rule py-3 last:border-b-0">
      <p className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <code className="font-mono text-sm font-semibold">{finding.kind}</code>
        <span className="text-sm text-ink-soft">
          {wcag} · {SOURCE[finding.source] ?? finding.source} · page {path(finding.page_url)}
        </span>
      </p>
      <p className="mt-1 text-sm">
        {plural(finding.instances, "element")}
        {finding.count_only && (
          <span className="text-ink-soft">
            {" "}
            (counted: a scan listed only some of the elements, so they are compared by number)
          </span>
        )}
      </p>
      {finding.selectors.length > 0 && (
        <ul className="mt-1 flex flex-wrap gap-1.5" aria-label="Elements">
          {finding.selectors.map((s) => (
            <li key={s}>
              <code className="rounded-sm bg-sunken px-1.5 py-0.5 font-mono text-xs break-all">{s}</code>
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

function Group({
  id,
  title,
  tone,
  count,
  findings,
  empty,
  children,
}: {
  id: string;
  title: string;
  tone: Tone;
  count: number;
  findings: ComparedFinding[];
  empty: string;
  children?: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="mt-8">
      <h3 id={id} className="flex flex-wrap items-center gap-3 font-display text-xl font-semibold">
        {title}
        <Badge tone={tone}>{plural(count, "element")}</Badge>
      </h3>
      {children}
      {findings.length ? (
        <ul className="mt-2 rounded-sm border border-rule bg-surface px-4">
          {findings.map((f) => (
            <FindingItem key={`${f.page_url} ${f.source} ${f.kind}`} finding={f} />
          ))}
        </ul>
      ) : (
        <p className="mt-2 text-ink-soft">{empty}</p>
      )}
    </section>
  );
}

function Changes({ changes, prefix }: { changes: FindingChanges; prefix: string }) {
  const c = countsOf(changes);
  return (
    <>
      <Group
        id={`${prefix}-gone`}
        title="No longer detected"
        tone="verified"
        count={c.no_longer_detected}
        findings={changes.no_longer_detected}
        empty="Nothing found earlier is missing from the later scan."
      >
        <p className="mt-1 text-sm text-ink-soft">
          Found in the earlier scan, not in the later one: the page changed. An element whose
          markup moved can also show up here and under New.
        </p>
      </Group>
      <Group
        id={`${prefix}-new`}
        title="New"
        tone="rejected"
        count={c.new}
        findings={changes.new}
        empty="Nothing new was found."
      />
      <Group
        id={`${prefix}-still`}
        title="Still detected"
        tone="human"
        count={c.still_detected}
        findings={changes.still_detected}
        empty="Nothing found earlier is still there."
      />
    </>
  );
}

export function CompareView({ data }: { data: CompareResponse }) {
  const { earlier, later, checked } = data;
  const c = countsOf(checked);
  const differ = countsOf(data.may_differ);
  const differTotal = differ.no_longer_detected + differ.new + differ.still_detected;
  return (
    <div>
      <dl className="mt-6 grid gap-4 sm:grid-cols-2">
        {[
          { label: "Earlier scan", scan: earlier, cls: "text-before" },
          { label: "Later scan", scan: later, cls: "text-after" },
        ].map(({ label, scan, cls }) => (
          <div key={scan.id} className="rounded-sm border border-rule bg-surface p-4">
            <dt className={`font-mono text-xs tracking-wide uppercase ${cls}`}>{label}</dt>
            <dd className="mt-1">
              <time dateTime={scan.created_at}>{when(scan.created_at)}</time>
              <span className="block font-display text-4xl font-semibold tabular-nums">
                {scan.score_before ?? "–"}
                <span className="ml-2 font-sans text-sm font-normal text-ink-soft">
                  automated score, as found
                </span>
              </span>
            </dd>
          </div>
        ))}
      </dl>

      <p className="mt-4 rounded-sm border border-rule bg-sunken p-3 text-sm">
        Janus compares what its automated checks found on the pages both scans audited. The
        fixes Janus suggests are not applied to your site, so a change here means the site
        itself changed. Automated checks can&apos;t verify everything: the report&apos;s manual
        checklist still applies.
      </p>

      <section aria-labelledby="checked-heading" className="mt-8">
        <h2 id="checked-heading" className="font-display text-2xl font-semibold">
          Automated checks
        </h2>
        <p className="mt-1 text-ink-soft">
          {plural(c.no_longer_detected, "element")} no longer detected, {c.new} new,{" "}
          {c.still_detected} still detected, on {plural(data.pages_compared.length, "page")}{" "}
          audited in both scans.
        </p>
        <Changes changes={checked} prefix="checked" />
      </section>

      {differTotal > 0 && (
        <section aria-labelledby="differ-heading" className="mt-10">
          <h2 id="differ-heading" className="font-display text-2xl font-semibold">
            Findings that can differ between runs
          </h2>
          <p className="mt-1 text-ink-soft">
            Image reviews, specialist judgments and possible issues involve an AI decision, so two
            scans of an unchanged page can disagree on them. They are not counted above.
          </p>
          <details className="mt-3 rounded-sm border border-rule bg-surface p-3">
            <summary className="cursor-pointer font-medium">
              Show them ({differ.no_longer_detected} no longer detected, {differ.new} new,{" "}
              {differ.still_detected} still detected)
            </summary>
            <Changes changes={data.may_differ} prefix="differ" />
          </details>
        </section>
      )}

      {data.pages_not_compared.length > 0 && (
        <section aria-labelledby="pages-heading" className="mt-10">
          <h2 id="pages-heading" className="font-display text-2xl font-semibold">
            Pages not compared
          </h2>
          <p className="mt-1 text-ink-soft">
            Only pages audited in both scans are compared; findings on these are left out.
          </p>
          <ul className="mt-2 rounded-sm border border-rule bg-surface px-4">
            {data.pages_not_compared.map((p) => (
              <li key={p.url} className="border-b border-rule py-2 last:border-b-0">
                <span className="font-mono text-sm break-all">{p.url}</span>
                <span className="block text-sm text-ink-soft">
                  Earlier: {PAGE_STATE[p.earlier]}. Later: {PAGE_STATE[p.later]}.
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

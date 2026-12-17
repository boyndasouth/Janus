import { diffWordsWithSpace } from "diff";
import type { ReactNode } from "react";

import { NOTICE } from "@/lib/copy/inspection";

/*
 * Condition found | Correction made, as a real table with column headers (screen readers
 * announce the header with each cell). Changed words are <del>/<ins>: struck through or
 * underlined as well as tinted, never colour alone.
 *
 * Below sm the two cells stack. `display: block` drops table semantics in some browsers, so the
 * table, rows, headers and cells carry explicit roles; the header row stays in the accessibility
 * tree (visually hidden) and each stacked cell shows its header as an aria-hidden label.
 */

const CODE = "font-mono text-sm leading-relaxed break-all whitespace-pre-wrap";
const HEAD = "border border-rule-strong bg-cabinet px-3 py-1.5 text-left font-mono text-sm font-medium tracking-wide uppercase";
const CELL = "block border border-rule-strong px-3 py-2 align-top sm:table-cell";

function NoticeTable({
  caption,
  made,
  found,
  correction,
}: {
  caption: string;
  made: string;
  found: ReactNode;
  correction: ReactNode;
}) {
  return (
    <table role="table" className="block w-full border-collapse text-sm sm:table sm:table-fixed">
      <caption className="block pb-1 text-left font-mono text-sm text-ink-soft sm:table-caption">{caption}</caption>
      <thead role="rowgroup" className="max-sm:sr-only">
        <tr role="row">
          <th role="columnheader" scope="col" className={`${HEAD} text-before`}>
            {NOTICE.found}
          </th>
          <th role="columnheader" scope="col" className={`${HEAD} text-after`}>
            {made}
          </th>
        </tr>
      </thead>
      <tbody role="rowgroup" className="block sm:table-row-group">
        <tr role="row" className="block sm:table-row">
          <td role="cell" className={`${CELL} bg-field`}>
            <span aria-hidden="true" className="mb-1 block font-mono text-sm tracking-wide text-before uppercase sm:hidden">
              {NOTICE.found}
            </span>
            {found}
          </td>
          <td role="cell" className={`${CELL} carbon border-t-0 sm:border-t`}>
            <span aria-hidden="true" className="mb-1 block font-mono text-sm tracking-wide text-after uppercase sm:hidden">
              {made}
            </span>
            {correction}
          </td>
        </tr>
      </tbody>
    </table>
  );
}

export function DiffView({ caption, before, after }: { caption: string; before: string; after: string }) {
  const parts = diffWordsWithSpace(before, after);
  return (
    <NoticeTable
      caption={caption}
      made={NOTICE.made}
      found={
        <pre className={CODE}>
          <code>
            {parts.map((p, n) =>
              p.added ? null : p.removed ? (
                <del key={n} className="bg-rejected-soft text-rejected decoration-2">
                  {p.value}
                </del>
              ) : (
                <span key={n}>{p.value}</span>
              ),
            )}
          </code>
        </pre>
      }
      correction={
        <pre className={CODE}>
          <code>
            {parts.map((p, n) =>
              p.removed ? null : p.added ? (
                <ins key={n} className="bg-verified-soft text-verified underline decoration-2">
                  {p.value}
                </ins>
              ) : (
                <span key={n}>{p.value}</span>
              ),
            )}
          </code>
        </pre>
      }
    />
  );
}

/** An attribute-only edit: the element as found, and the attribute changes made to it. */
export function AttrChangeView({
  caption,
  before,
  set,
  remove,
}: {
  caption: string;
  before: string;
  set: Record<string, string>;
  remove: string[];
}) {
  return (
    <NoticeTable
      caption={caption}
      made={NOTICE.madeAttrs}
      found={
        <pre className={CODE}>
          <code>{before}</code>
        </pre>
      }
      correction={
        <ul className="font-mono text-sm leading-relaxed break-all">
          {Object.entries(set).map(([k, v]) => (
            <li key={k}>
              <ins className="bg-verified-soft text-verified underline decoration-2">{`${k}="${v}"`}</ins>
            </li>
          ))}
          {remove.map((k) => (
            <li key={k}>
              <del className="bg-rejected-soft text-rejected decoration-2">{k}</del>{" "}
              <span className="font-sans text-ink-soft">{NOTICE.removed}</span>
            </li>
          ))}
        </ul>
      }
    />
  );
}

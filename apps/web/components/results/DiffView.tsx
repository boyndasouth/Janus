import { diffWordsWithSpace } from "diff";

/**
 * Before and after side by side, in a table with column headers (screen readers announce
 * "Before" / "After" with each cell). Changed words are <del>/<ins>: struck through or
 * underlined as well as tinted, never colour alone.
 */
export function DiffView({
  caption,
  before,
  after,
}: {
  caption: string;
  before: string;
  after: string;
}) {
  const parts = diffWordsWithSpace(before, after);
  return (
    <table className="w-full table-fixed border-collapse text-sm">
      <caption className="pb-1 text-left font-mono text-xs text-ink-soft">{caption}</caption>
      <thead>
        <tr>
          <th scope="col" className="border border-rule bg-sunken px-3 py-1 text-left font-mono text-xs tracking-wide text-before uppercase">
            Before
          </th>
          <th scope="col" className="border border-rule bg-sunken px-3 py-1 text-left font-mono text-xs tracking-wide text-after uppercase">
            After
          </th>
        </tr>
      </thead>
      <tbody>
        <tr className="align-top">
          <td className="border border-rule bg-paper px-3 py-2">
            <pre className="font-mono text-[13px] leading-relaxed break-all whitespace-pre-wrap">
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
          </td>
          <td className="border border-rule bg-paper px-3 py-2">
            <pre className="font-mono text-[13px] leading-relaxed break-all whitespace-pre-wrap">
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
          </td>
        </tr>
      </tbody>
    </table>
  );
}

/** An attribute-only edit: the element as it was, and the attribute changes made to it. */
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
    <table className="w-full table-fixed border-collapse text-sm">
      <caption className="pb-1 text-left font-mono text-xs text-ink-soft">{caption}</caption>
      <thead>
        <tr>
          <th scope="col" className="border border-rule bg-sunken px-3 py-1 text-left font-mono text-xs tracking-wide text-before uppercase">
            Before
          </th>
          <th scope="col" className="border border-rule bg-sunken px-3 py-1 text-left font-mono text-xs tracking-wide text-after uppercase">
            After: attribute changes
          </th>
        </tr>
      </thead>
      <tbody>
        <tr className="align-top">
          <td className="border border-rule bg-paper px-3 py-2">
            <pre className="font-mono text-[13px] leading-relaxed break-all whitespace-pre-wrap">
              <code>{before}</code>
            </pre>
          </td>
          <td className="border border-rule bg-paper px-3 py-2">
            <ul className="font-mono text-[13px] leading-relaxed">
              {Object.entries(set).map(([k, v]) => (
                <li key={k}>
                  <ins className="bg-verified-soft text-verified underline decoration-2">{`${k}="${v}"`}</ins>
                </li>
              ))}
              {remove.map((k) => (
                <li key={k}>
                  <del className="bg-rejected-soft text-rejected decoration-2">{k}</del>{" "}
                  <span className="font-sans text-ink-soft">(removed)</span>
                </li>
              ))}
            </ul>
          </td>
        </tr>
      </tbody>
    </table>
  );
}

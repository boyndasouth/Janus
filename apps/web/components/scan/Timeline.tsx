"use client";

import { type ReactNode, useMemo, useState } from "react";

import { CheckIcon, CrossIcon, DotIcon, PersonIcon } from "@/components/icons";
import { cx } from "@/lib/cx";
import { describeEvent, type Line } from "@/lib/events/describe";
import type { ScanEvent } from "@/lib/types";

const KIND: Record<Exclude<Line["kind"], "step">, { icon: ReactNode; className: string; word?: string }> = {
  good: { icon: <CheckIcon />, className: "text-verified", word: "Success" },
  bad: { icon: <CrossIcon />, className: "text-rejected", word: "Problem" },
  human: { icon: <PersonIcon />, className: "text-human", word: "Needs attention" },
  info: { icon: <DotIcon />, className: "text-ink-soft" },
};

type Item = { id: number; ts: string; line: Line };
type Group = { id: number; title: string; items: Item[] };

/** Events grouped under the flow step they happened in. */
export function groupByStep(items: Item[]): Group[] {
  const groups: Group[] = [{ id: 0, title: "Starting", items: [] }];
  for (const item of items) {
    if (item.line.kind === "step") groups.push({ id: item.id, title: item.line.text, items: [] });
    else groups[groups.length - 1]!.items.push(item);
  }
  return groups.filter((g) => g.items.length > 0 || g.id !== 0);
}

const SHOWN = 16;

/** Keep the newest `max` items across groups (groups and items already newest first). */
export function limitGroups(groups: Group[], max: number): { groups: Group[]; hidden: number } {
  const out: Group[] = [];
  let left = max;
  let hidden = 0;
  for (const g of groups) {
    const keep = g.items.slice(0, Math.max(0, left));
    hidden += g.items.length - keep.length;
    left -= keep.length;
    out.push({ ...g, items: keep });
  }
  return { groups: out, hidden };
}

function time(ts: string): string {
  return new Date(ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

/** The event timeline, newest step first. Not a live region: LiveRegion announces milestones. */
export function Timeline({ events, titles }: { events: ScanEvent[]; titles: Record<string, string> }) {
  const [all, setAll] = useState(false);
  const { groups: shown, hidden } = useMemo(() => {
    const items = events
      .map((e) => ({ id: e.id, ts: e.ts, line: describeEvent(e, titles) }))
      .filter((l): l is Item => l.line !== null);
    const newest = groupByStep(items)
      .reverse()
      .map((g) => ({ ...g, items: [...g.items].reverse() }));
    return limitGroups(newest, all ? Number.POSITIVE_INFINITY : SHOWN);
  }, [events, titles, all]);

  if (!shown.length) return <p className="text-ink-soft">Waiting for the first events…</p>;

  return (
    <div>
      <ol className="flex flex-col gap-4" aria-label="Scan steps, newest first">
        {shown
          .filter((g) => g.items.length || g === shown[0])
          .map((g) => (
            <li key={g.id}>
              <h3 className="border-b border-rule-strong pb-1 font-mono text-sm font-medium tracking-wide uppercase">
                {g.title}
              </h3>
              <ol className="mt-2 flex flex-col gap-2">
                {g.items.map(({ id, ts, line }) => {
                  const kind = KIND[line.kind as Exclude<Line["kind"], "step">];
                  return (
                    <li key={id} className="grid grid-cols-[auto_auto_minmax(0,1fr)] gap-x-2 font-mono text-sm leading-relaxed">
                      <time dateTime={ts} className="whitespace-nowrap text-ink-soft">
                        {time(ts)}
                      </time>
                      <span className={cx("mt-1 shrink-0", kind.className)}>
                        {kind.icon}
                        {kind.word && <span className="sr-only">{kind.word}: </span>}
                      </span>
                      <span className="break-words">{line.text}</span>
                    </li>
                  );
                })}
              </ol>
            </li>
          ))}
      </ol>
      {hidden > 0 && (
        <button type="button" onClick={() => setAll(true)} className="mt-4 min-h-11 text-sm underline underline-offset-4">
          Show {hidden} earlier {hidden === 1 ? "event" : "events"}
        </button>
      )}
    </div>
  );
}

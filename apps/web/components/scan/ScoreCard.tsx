"use client";

import { useEffect, useState } from "react";

import { Badge } from "@/components/ui/StatusBadge";
import { useReducedMotion } from "@/lib/use-reduced-motion";

function useCountUp(target: number | null, reduced: boolean): number | null {
  const [shown, setShown] = useState<number | null>(target);
  useEffect(() => {
    if (target === null || reduced) return;
    let frame = 0;
    const start = performance.now();
    const from = 0;
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / 900);
      setShown(Math.round(from + (target - from) * (1 - (1 - t) ** 3)));
      if (t < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [target, reduced]);
  return reduced ? target : shown;
}

export function ScoreCard({
  before,
  after,
  counts,
  finished,
}: {
  before: number | null;
  after: number | null;
  counts: { verified: number; partly_fixed?: number; rejected: number; needs_human: number };
  finished: boolean;
}) {
  const reduced = useReducedMotion();
  const shownAfter = useCountUp(after, reduced);
  return (
    <section aria-labelledby="score-heading" className="rounded-sm border border-rule-strong bg-surface">
      <h2 id="score-heading" className="border-b border-rule px-4 py-2 font-mono text-xs tracking-wide text-ink-soft uppercase">
        Automated score
      </h2>
      <dl className="janus-split grid grid-cols-2">
        <div className="p-4">
          <dt className="font-mono text-xs tracking-wide text-before uppercase">Before</dt>
          <dd className="font-display text-5xl font-semibold tabular-nums">{before ?? "–"}</dd>
        </div>
        <div className="p-4">
          <dt className="font-mono text-xs tracking-wide text-after uppercase">After</dt>
          <dd className="font-display text-5xl font-semibold tabular-nums">
            {after === null ? "–" : (shownAfter ?? after)}
          </dd>
        </div>
      </dl>
      <div className="flex flex-wrap gap-2 border-t border-rule p-4">
        <Badge tone="verified">{counts.verified} verified</Badge>
        {(counts.partly_fixed ?? 0) > 0 && <Badge tone="human">{counts.partly_fixed} partly fixed</Badge>}
        <Badge tone="rejected">{counts.rejected} rejected</Badge>
        <Badge tone="human">{counts.needs_human} need a person</Badge>
      </div>
      <p className="border-t border-rule px-4 py-3 text-sm text-ink-soft">
        {after === null
          ? finished
            ? "No after-score: nothing was verified and re-audited together."
            : "The after-score appears once verified fixes are re-audited together."
          : "Out of 100, from automated checks only. A higher score is not a statement that the site meets a standard."}
      </p>
    </section>
  );
}

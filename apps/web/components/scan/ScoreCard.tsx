"use client";

import { useEffect, useState } from "react";

import { Stamp } from "@/components/ui/Stamp";
import { SCORE } from "@/lib/copy/inspection";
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

function ScoreBox({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="flex flex-col gap-2 p-4">
      <dt className="text-sm font-semibold">{label}</dt>
      <dd className="w-fit min-w-[4.5ch] border-2 border-ink bg-field px-3 py-1 text-center font-display text-5xl font-extrabold tabular-nums">
        {value}
      </dd>
    </div>
  );
}

/**
 * The inspection scorecard: the score at the first inspection and at re-inspection in boxes, the
 * difference as a stamp ("+65 points", "No change"), and the counts in words.
 */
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
  // The delta stamp thunks only when the score arrives while the page is open.
  const [afterAtFirstRender] = useState(after);
  const delta = before !== null && after !== null ? after - before : null;
  const lines = [
    `${counts.verified} ${SCORE.passed}`,
    ...((counts.partly_fixed ?? 0) > 0 ? [`${counts.partly_fixed} ${SCORE.partly}`] : []),
    `${counts.rejected} ${SCORE.failed}`,
    `${counts.needs_human} ${SCORE.referred}`,
  ];
  return (
    <section aria-labelledby="score-heading" className="sheet rounded-sm">
      <h2 id="score-heading" className="border-b-2 border-ink px-4 py-2.5 font-display text-sm font-extrabold tracking-wide uppercase">
        {SCORE.title}
      </h2>
      <dl className="grid grid-cols-2">
        <ScoreBox label={SCORE.initial} value={before ?? "–"} />
        <ScoreBox label={SCORE.reinspection} value={after === null ? "–" : (shownAfter ?? after)} />
      </dl>
      {delta !== null && (
        <p className="px-4 pb-3">
          <Stamp
            key={delta}
            ink={delta > 0 ? "ledger" : delta < 0 ? "red" : "ink"}
            animate={afterAtFirstRender === null}
          >
            {delta === 0 ? SCORE.noChange : SCORE.points(delta)}
          </Stamp>
        </p>
      )}
      <ul className="flex flex-col gap-0.5 border-t border-rule-strong px-4 py-3 text-sm">
        {lines.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
      <p className="border-t border-rule-strong px-4 py-3 text-sm text-ink-soft">
        {after === null ? (finished ? SCORE.noAfterFinished : SCORE.noAfterYet) : SCORE.footnote}
      </p>
    </section>
  );
}

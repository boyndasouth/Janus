/** A rubber stamp: real text in the DOM (sentence case; uppercase is CSS only), a double-rule
 * border and a small cosmetic rotation. Status is always the words, never the ink colour or
 * the tilt (WCAG 1.4.1). The rotation goes to 0 with reduced motion or more contrast. */
import type { CSSProperties } from "react";

import type { Tone } from "@/components/ui/StatusBadge";
import { cx } from "@/lib/cx";

export type Ink = "red" | "ledger" | "ink";

/** Older Badge tones, mapped to the two stamp inks plus black (design doc §4). */
export const TONE_INK: Record<Tone, Ink> = {
  verified: "ledger",
  accent: "ledger",
  rejected: "red",
  human: "ink",
  neutral: "ink",
};

/** A stable tilt from the words: -2° to +3° in half-degree steps, the same on every render. */
export function stampTilt(text: string): number {
  let h = 0;
  for (const ch of text) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return ((h % 11) - 4) / 2;
}

export function Stamp({
  children,
  ink,
  tone,
  size = "md",
  animate = false,
  className,
}: {
  children: string;
  ink?: Ink;
  tone?: Tone;
  size?: "md" | "lg";
  /** One "thunk" on mount: only for a stamp that changed during a live scan. */
  animate?: boolean;
  className?: string;
}) {
  const color = ink ?? (tone ? TONE_INK[tone] : "ink");
  const style = { "--stamp-rot": `${stampTilt(children)}deg` } as CSSProperties;
  return (
    <span
      className={cx("stamp", `stamp-${color}`, size === "lg" && "stamp-lg", animate && "stamp-new", className)}
      style={style}
      data-ink={color}
    >
      {children}
    </span>
  );
}

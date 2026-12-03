/** Status words with an icon: never colour alone (WCAG 1.4.1). */
import type { ReactNode } from "react";

import { CheckIcon, CrossIcon, DotIcon, PersonIcon } from "@/components/icons";
import { cx } from "@/lib/cx";

export type Tone = "verified" | "rejected" | "human" | "neutral" | "accent";

const tones: Record<Tone, string> = {
  verified: "bg-verified-soft text-verified border-verified/40",
  rejected: "bg-rejected-soft text-rejected border-rejected/40",
  human: "bg-human-soft text-human border-human/40",
  neutral: "bg-sunken text-ink-soft border-rule",
  accent: "bg-accent-soft text-ink border-accent/40",
};

const icons: Record<Tone, ReactNode> = {
  verified: <CheckIcon />,
  rejected: <CrossIcon />,
  human: <PersonIcon />,
  neutral: <DotIcon />,
  accent: <DotIcon />,
};

export function Badge({ tone, children }: { tone: Tone; children: ReactNode }) {
  return (
    <span
      className={cx(
        "inline-flex items-center gap-1 rounded-sm border px-2 py-0.5 text-sm font-medium",
        tones[tone],
      )}
    >
      {icons[tone]}
      {children}
    </span>
  );
}

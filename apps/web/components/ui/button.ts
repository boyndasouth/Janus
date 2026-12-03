import { cx } from "@/lib/cx";

type Variant = "primary" | "secondary" | "quiet";

const base =
  "inline-flex items-center justify-center gap-2 rounded-sm font-medium transition-colors " +
  "disabled:cursor-not-allowed disabled:opacity-60 min-h-11 px-4";

const variants: Record<Variant, string> = {
  primary: "bg-accent text-accent-ink hover:bg-ink hover:text-paper",
  secondary: "border border-rule-strong bg-surface text-ink hover:border-ink",
  quiet: "text-ink underline-offset-4 hover:underline px-2",
};

/** Class names for a button or a link styled as one. */
export function buttonClass(variant: Variant = "primary", extra?: string): string {
  return cx(base, variants[variant], extra);
}

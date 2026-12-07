import Link from "next/link";

import { ThemeSwitch } from "./ThemeSwitch";

export function SiteFooter() {
  return (
    <footer className="mt-24 border-t border-rule">
      <div className="mx-auto flex max-w-6xl flex-col gap-4 px-4 py-8 text-sm text-ink-soft sm:flex-row sm:items-center sm:justify-between sm:px-6">
        <p className="max-w-xl">
          Janus fixes problems at the source and proves each fix in a browser. Automated checks
          find some barriers, not all: a person still needs to review what is listed under
          “Needs a human”.
        </p>
        <div className="flex items-center gap-6">
          <Link href="/bot" className="underline underline-offset-4">About JanusBot</Link>
          <ThemeSwitch />
        </div>
      </div>
    </footer>
  );
}

import Link from "next/link";

import { OFFICE, TABS } from "@/lib/copy/inspection";

import { ThemeSwitch } from "./ThemeSwitch";

export function SiteFooter() {
  return (
    <footer className="mt-24 border-t-2 border-ink">
      <div className="mx-auto flex max-w-6xl flex-col gap-4 px-4 py-8 text-sm text-ink-soft sm:flex-row sm:items-center sm:justify-between sm:px-6">
        <div className="flex max-w-xl flex-col gap-2">
          <p>
            Janus fixes problems at the source and proves each fix in a browser. Automated checks
            find some barriers, not all: a person still needs to review what is listed under
            “{TABS.referred}”.
          </p>
          <p>{OFFICE.footerNote}</p>
        </div>
        <div className="flex items-center gap-6">
          <Link href="/bot" className="underline underline-offset-4">About JanusBot</Link>
          <ThemeSwitch />
        </div>
      </div>
    </footer>
  );
}

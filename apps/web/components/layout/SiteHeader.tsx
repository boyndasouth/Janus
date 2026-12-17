import Link from "next/link";

import { JanusMark } from "@/components/icons";
import { OFFICE } from "@/lib/copy/inspection";

import { AuthMenu } from "./AuthMenu";

export function SiteHeader() {
  return (
    <header className="border-b-2 border-ink">
      <a href="#main" className="skip-link">
        Skip to content
      </a>
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-4 py-3 sm:px-6">
        <Link href="/" className="flex items-center gap-2 no-underline">
          <JanusMark className="text-2xl" />
          <span className="flex flex-col leading-none">
            <span className="font-display text-2xl font-extrabold tracking-tight">Janus</span>
            <span className="mt-0.5 font-mono text-sm text-ink-soft">{OFFICE.name}</span>
          </span>
        </Link>
        <nav aria-label="Main" className="flex flex-wrap items-center gap-x-5 gap-y-2">
          <ul className="flex items-center gap-5 text-[0.95rem]">
            <li>
              <Link href="/" className="underline-offset-4 hover:underline">
                Scan a site
              </Link>
            </li>
            <li>
              <Link href="/how-it-works" className="underline-offset-4 hover:underline">
                How it works
              </Link>
            </li>
          </ul>
          <AuthMenu />
        </nav>
      </div>
    </header>
  );
}

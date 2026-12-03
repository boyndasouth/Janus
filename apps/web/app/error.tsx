"use client";

import Link from "next/link";

/** Any error while rendering a page. Shows no error details: they stay in the server log. */
export default function ErrorPage({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <div className="mx-auto max-w-6xl px-4 py-20 sm:px-6">
      <h1 className="font-display text-4xl font-semibold">Something went wrong</h1>
      <p className="mt-3 max-w-xl text-ink-soft">
        This page could not be shown. The scanning service may be restarting; scans and reports
        are kept, so trying again in a minute usually works.
      </p>
      <div className="mt-6 flex flex-wrap gap-6">
        <button type="button" onClick={reset} className="underline underline-offset-4">
          Try again
        </button>
        <Link href="/" className="underline underline-offset-4">
          Go to the start page
        </Link>
      </div>
    </div>
  );
}

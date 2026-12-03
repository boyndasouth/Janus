"use client";

import { useRouter } from "next/navigation";
import { useId, useRef, useState } from "react";

import { AlertIcon, ArrowIcon } from "@/components/icons";
import { SignInButton } from "@/components/layout/AuthMenu";
import { buttonClass } from "@/components/ui/button";
import { browserCall } from "@/lib/browser-api";
import { ApiError, type ErrorView, scanErrorView } from "@/lib/errors";
import { normalizeScanUrl, PAGE_CAP } from "@/lib/scan-url";
import { useSession } from "@/lib/use-session";

export function ScanForm() {
  const router = useRouter();
  const session = useSession();
  const signedIn = !!session;
  const cap = signedIn ? PAGE_CAP.signedIn : PAGE_CAP.anonymous;
  const ids = { url: useId(), urlHelp: useId(), urlError: useId(), pages: useId() };
  const input = useRef<HTMLInputElement>(null);
  const [error, setError] = useState<ErrorView | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(form: FormData) {
    const url = normalizeScanUrl(String(form.get("url") ?? ""));
    const pages = Number(form.get("pages") ?? cap);
    if (!url) {
      setError({ where: "field", message: "Enter the address of the site to scan." });
      input.current?.focus();
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const created = await browserCall((api) =>
        api.POST("/api/scans", { body: { url, pages: Math.min(pages, cap) } }),
      );
      const slug = encodeURIComponent(created.share_slug);
      router.push(`/scan/${created.scan_id}?slug=${slug}`);
    } catch (caught) {
      const apiError =
        caught instanceof ApiError ? caught : new ApiError(0, "unknown", "Something went wrong.");
      const view = scanErrorView(apiError, signedIn);
      setError(view);
      setBusy(false);
      if (view.where === "field") input.current?.focus();
    }
  }

  const fieldError = error?.where === "field" ? error : null;
  const pageError = error?.where === "page" ? error : null;

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        void submit(new FormData(event.currentTarget));
      }}
      noValidate
      aria-label="Scan a website"
      className="rounded-sm border border-rule-strong bg-surface p-5 shadow-[6px_6px_0_var(--rule)] sm:p-6"
    >
      <div className="flex flex-col gap-2">
        <label htmlFor={ids.url} className="font-medium">
          Website address
        </label>
        <p id={ids.urlHelp} className="text-sm text-ink-soft">
          A public page, e.g. https://example.gov/. Janus stays on the same site.
        </p>
        <div className="flex flex-col gap-3 sm:flex-row">
          <input
            ref={input}
            id={ids.url}
            name="url"
            type="url"
            inputMode="url"
            autoComplete="url"
            spellCheck={false}
            required
            placeholder="https://example.gov/"
            aria-invalid={fieldError ? true : undefined}
            aria-describedby={fieldError ? `${ids.urlError} ${ids.urlHelp}` : ids.urlHelp}
            className="min-h-11 flex-1 rounded-sm border border-rule-strong bg-paper px-3 font-mono text-[0.95rem] placeholder:text-ink-soft aria-[invalid=true]:border-rejected"
          />
          <button type="submit" className={buttonClass("primary", "sm:w-36")} disabled={busy}>
            {busy ? "Starting…" : "Scan"}
            {!busy && <ArrowIcon />}
          </button>
        </div>
        {fieldError && (
          <p id={ids.urlError} className="flex items-start gap-1.5 text-sm text-rejected">
            <AlertIcon className="mt-0.5 shrink-0" />
            <span>{fieldError.message}</span>
          </p>
        )}
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-3 text-sm">
        <label htmlFor={ids.pages}>Pages to audit</label>
        <select
          id={ids.pages}
          name="pages"
          defaultValue={String(PAGE_CAP.anonymous)}
          className="min-h-11 rounded-sm border border-rule-strong bg-paper px-2"
        >
          {Array.from({ length: cap }, (_, n) => n + 1).map((n) => (
            <option key={n} value={n}>
              {n}
            </option>
          ))}
        </select>
        <span className="text-ink-soft">
          {signedIn
            ? `Up to ${PAGE_CAP.signedIn} pages while signed in.`
            : `Up to ${PAGE_CAP.anonymous} pages; ${PAGE_CAP.signedIn} when signed in.`}
        </span>
      </div>
      {pageError && (
        <div
          role="alert"
          className="mt-4 flex flex-col gap-3 rounded-sm border border-rejected/50 bg-rejected-soft p-3 text-ink sm:flex-row sm:items-center sm:justify-between"
        >
          <p className="flex items-start gap-1.5">
            <AlertIcon className="mt-1 shrink-0 text-rejected" />
            <span>
              {pageError.message}
              {pageError.hint && <span className="block text-ink-soft">{pageError.hint}</span>}
            </span>
          </p>
          {pageError.hint && !signedIn && <SignInButton label="Sign in for more" />}
        </div>
      )}
    </form>
  );
}

"use client";

import { useRouter } from "next/navigation";
import { useId, useRef, useState } from "react";

import { AlertIcon, ArrowIcon } from "@/components/icons";
import { SignInButton } from "@/components/layout/AuthMenu";
import { buttonClass } from "@/components/ui/button";
import { browserCall } from "@/lib/browser-api";
import { ApiError, type ErrorView, scanErrorView } from "@/lib/errors";
import { normalizeScanUrl, PAGE_CAP } from "@/lib/scan-url";
import { LANDING } from "@/lib/copy/inspection";
import { useSession } from "@/lib/use-session";

export function ScanForm() {
  const router = useRouter();
  const session = useSession();
  const signedIn = !!session;
  const cap = signedIn ? PAGE_CAP.signedIn : PAGE_CAP.anonymous;
  const ids = { url: useId(), urlHelp: useId(), urlError: useId(), pages: useId(), pagesHelp: useId(), title: useId() };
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
    // Container query: beside the form only when the form itself has room (not in the hero column).
    <div className="@container">
    <div className="grid gap-4 @2xl:grid-cols-[minmax(0,1fr)_13rem] @2xl:items-start">
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void submit(new FormData(event.currentTarget));
        }}
        noValidate
        aria-labelledby={ids.title}
        className="sheet rounded-sm"
      >
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b-2 border-ink px-4 py-3 sm:px-5">
          <h2 id={ids.title} className="font-display text-lg font-extrabold tracking-wide uppercase">
            {LANDING.formTitle}
          </h2>
          <p className="font-mono text-sm text-ink-soft">{LANDING.formNumber}</p>
        </div>
        <fieldset className="flex flex-col gap-4 px-4 pt-3 pb-4 sm:px-5">
          <legend className="pt-1 font-mono text-sm text-ink-soft">{LANDING.legend}</legend>
          <div className="flex flex-col gap-1.5">
            <label htmlFor={ids.url} className="text-sm font-semibold">
              <span aria-hidden="true" className="field-no">1.</span>
              {LANDING.urlLabel}
            </label>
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
              className="min-h-11 w-full rounded-none border border-rule-strong bg-paper px-3 font-mono text-[0.95rem] placeholder:text-ink-soft aria-[invalid=true]:border-2 aria-[invalid=true]:border-rejected"
            />
            {fieldError && (
              <p id={ids.urlError} className="flex items-start gap-1.5 text-sm font-semibold text-rejected">
                <AlertIcon className="mt-0.5 shrink-0" />
                <span>{fieldError.message}</span>
              </p>
            )}
            <p id={ids.urlHelp} className="text-sm text-ink-soft">
              {LANDING.urlHelp}
            </p>
          </div>
          <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
            <div className="flex flex-col gap-1.5">
              <label htmlFor={ids.pages} className="text-sm font-semibold">
                <span aria-hidden="true" className="field-no">2.</span>
                {LANDING.pagesLabel}
              </label>
              <select
                id={ids.pages}
                name="pages"
                defaultValue={String(PAGE_CAP.anonymous)}
                aria-describedby={ids.pagesHelp}
                className="min-h-11 w-28 rounded-none border border-rule-strong bg-paper px-2"
              >
                {Array.from({ length: cap }, (_, n) => n + 1).map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
              <p id={ids.pagesHelp} className="text-sm text-ink-soft">
                {LANDING.pagesHelp(PAGE_CAP.anonymous, PAGE_CAP.signedIn, signedIn)}
              </p>
            </div>
            <button type="submit" className={buttonClass("primary", "sm:min-w-48")} disabled={busy}>
              {busy ? LANDING.busy : LANDING.submit}
              {!busy && <ArrowIcon />}
            </button>
          </div>
        </fieldset>
        {pageError && (
          <div
            role="alert"
            className="mx-4 mb-4 flex flex-col gap-3 rounded-sm border-2 border-rejected bg-rejected-soft p-3 text-ink sm:mx-5 sm:flex-row sm:items-center sm:justify-between"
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
        <p className="border-t border-rule-strong px-4 py-3 text-sm sm:px-5">{LANDING.finePrint}</p>
      </form>
      <div className="office-use @container rounded-sm p-4 text-sm">
        <p className="font-mono font-medium tracking-wide uppercase">{LANDING.officeUse}</p>
        <dl className="mt-2 grid gap-1.5 @sm:grid-cols-3 @sm:gap-4">
          <div>
            <dt className="text-ink-soft">{LANDING.officeReceived}</dt>
            <dd>{LANDING.officeOnFiling}</dd>
          </div>
          <div>
            <dt className="text-ink-soft">{LANDING.officeInspector}</dt>
            <dd>{LANDING.officeAssigned}</dd>
          </div>
          <div>
            <dt className="text-ink-soft">{LANDING.officeCase}</dt>
            <dd>{LANDING.officeIssued}</dd>
          </div>
        </dl>
      </div>
    </div>
    </div>
  );
}

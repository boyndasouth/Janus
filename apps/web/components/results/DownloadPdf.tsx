"use client";

import { useId, useState } from "react";

import { DownloadIcon } from "@/components/icons";
import { buttonClass } from "@/components/ui/button";
import { browserCall } from "@/lib/browser-api";
import { caseNumber, FILE } from "@/lib/copy/inspection";
import { ApiError } from "@/lib/errors";

/** The PDF's file name, the same as the API's Content-Disposition (janus/report_print.py). */
export function pdfFileName(scanId: string, createdAt?: string | null): string {
  return `janus-inspectors-file-${caseNumber(scanId, createdAt)}.pdf`;
}

function save(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/**
 * Downloads the inspector's file as a tagged PDF rendered by the API (owner's token or the
 * share slug, like the report itself). While it is being prepared the button stays focusable
 * (aria-disabled) and the state is spoken through role=status; failures use role=alert with
 * the API's own message (409 not ready, 429 rate limit, 503 busy).
 */
export function DownloadPdf({ scanId, slug, createdAt }: { scanId: string; slug?: string; createdAt?: string | null }) {
  const [state, setState] = useState<"idle" | "busy" | "done">("idle");
  const [error, setError] = useState<string | null>(null);
  const noteId = useId();

  async function download() {
    if (state === "busy") return;
    setState("busy");
    setError(null);
    try {
      const blob = await browserCall(
        (api) =>
          api.GET("/api/scans/{scan_id}/report.pdf", {
            params: { path: { scan_id: scanId } },
            parseAs: "blob",
          }),
        { slug },
      );
      save(blob as Blob, pdfFileName(scanId, createdAt));
      setState("done");
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The PDF could not be downloaded. Please try again.");
      setState("idle");
    }
  }

  return (
    <div className="flex flex-col items-start gap-1" data-print="hide">
      <button
        type="button"
        onClick={download}
        aria-disabled={state === "busy"}
        aria-describedby={noteId}
        className={buttonClass("secondary")}
      >
        <DownloadIcon />
        {FILE.pdf}
      </button>
      <p id={noteId} className="text-sm text-ink-soft">
        {FILE.pdfNote}
      </p>
      <p role="status" className="text-sm">
        {state === "busy" && FILE.pdfPreparing}
        {state === "done" && FILE.pdfDone}
      </p>
      {error && (
        <p role="alert" className="border-l-4 border-rejected bg-rejected-soft p-2 text-sm">
          {error}
        </p>
      )}
    </div>
  );
}

"use client";

import { useState } from "react";

import { CopyIcon } from "@/components/icons";
import { buttonClass } from "@/components/ui/button";

/** Copies the read-only report link. The result is spoken through role=status. */
export function CopyLink({ slug }: { slug: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const [url, setUrl] = useState("");

  async function copy() {
    const link = `${window.location.origin}/r/${encodeURIComponent(slug)}`;
    setUrl(link);
    try {
      await navigator.clipboard.writeText(link);
      setState("copied");
    } catch {
      setState("failed");
    }
  }

  return (
    <div className="flex flex-col items-start gap-1">
      <button type="button" onClick={copy} className={buttonClass("secondary")}>
        <CopyIcon />
        Copy share link
      </button>
      <p role="status" className="text-sm text-ink-soft">
        {state === "copied" && "Link copied. Anyone with it can read this report."}
        {state === "failed" && (
          <>
            Copy this link: <span className="font-mono break-all select-all">{url}</span>
          </>
        )}
      </p>
    </div>
  );
}

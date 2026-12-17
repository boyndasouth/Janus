"use client";

import { useRef, useState } from "react";

import { NOTICE } from "@/lib/copy/inspection";

/** Before/after screenshots as exhibits (signed URLs, valid ~1 hour). The object name says
 * which is which. The tape on each photo is a CSS decoration (.exhibit::before). */
export function Evidence({ urls, onExpired }: { urls: string[]; onExpired?: () => void }) {
  const [broken, setBroken] = useState<string[]>([]);
  const refreshed = useRef(false); // ask for fresh links once, never in a loop
  if (!urls.length) return null;
  const label = (url: string) => {
    const name = decodeURIComponent(new URL(url).pathname.split("/").pop() ?? "");
    return /-before\b/.test(name) ? NOTICE.exhibitA : /-after\b/.test(name) ? NOTICE.exhibitB : NOTICE.exhibit;
  };
  const shown = urls.filter((u) => !broken.includes(u));
  return (
    <figure className="mt-4">
      <figcaption className="font-display text-base font-bold">{NOTICE.photos}</figcaption>
      <ul className="mt-3 grid gap-5 sm:grid-cols-2">
        {shown.map((url) => (
          <li key={url} className="exhibit border border-rule-strong bg-field p-2 pt-3">
            <p className="font-mono text-sm tracking-wide uppercase">{label(url)}</p>
            {/* eslint-disable-next-line @next/next/no-img-element -- short-lived signed URLs */}
            <img
              src={url}
              alt={NOTICE.exhibitAlt(label(url))}
              loading="lazy"
              className="mt-1 max-h-60 w-full object-contain"
              onError={() => {
                setBroken((b) => [...b, url]);
                if (!refreshed.current) {
                  refreshed.current = true;
                  onExpired?.();
                }
              }}
            />
          </li>
        ))}
      </ul>
      {broken.length > 0 && shown.length === 0 && <p className="text-sm text-ink-soft">{NOTICE.expired}</p>}
    </figure>
  );
}

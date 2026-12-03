"use client";

import { useRef, useState } from "react";

/** Before/after screenshots (signed URLs, valid ~1 hour). The object name says which is which. */
export function Evidence({ urls, onExpired }: { urls: string[]; onExpired?: () => void }) {
  const [broken, setBroken] = useState<string[]>([]);
  const refreshed = useRef(false); // ask for fresh links once, never in a loop
  if (!urls.length) return null;
  const label = (url: string) => {
    const name = decodeURIComponent(new URL(url).pathname.split("/").pop() ?? "");
    return /-before\b/.test(name) ? "Before" : /-after\b/.test(name) ? "After" : "Screenshot";
  };
  const shown = urls.filter((u) => !broken.includes(u));
  return (
    <figure className="mt-3">
      <figcaption className="text-sm text-ink-soft">Evidence from the browser re-test</figcaption>
      <ul className="mt-2 grid gap-3 sm:grid-cols-2">
        {shown.map((url) => (
          <li key={url} className="rounded-sm border border-rule bg-paper p-2">
            <p className="font-mono text-xs tracking-wide uppercase">{label(url)}</p>
            {/* eslint-disable-next-line @next/next/no-img-element -- short-lived signed URLs */}
            <img
              src={url}
              alt={`${label(url)} the fix: screenshot of the affected element`}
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
      {broken.length > 0 && shown.length === 0 && (
        <p className="text-sm text-ink-soft">The screenshot links expired; reload the page to see them.</p>
      )}
    </figure>
  );
}

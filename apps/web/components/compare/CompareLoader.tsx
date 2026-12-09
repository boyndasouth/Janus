"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { browserCall } from "@/lib/browser-api";
import { ApiError } from "@/lib/errors";
import type { CompareResponse } from "@/lib/types";

import { CompareView } from "./CompareView";

function host(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

export function scanHref(id: string, slug: string | null): string {
  return slug ? `/scan/${id}?slug=${encodeURIComponent(slug)}` : `/scan/${id}`;
}

export function CompareLoader({
  scanId,
  withId,
  slug,
  withSlug,
}: {
  scanId: string;
  withId: string | null;
  slug: string | null;
  withSlug: string | null;
}) {
  const [data, setData] = useState<CompareResponse | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    if (!withId) return;
    let live = true;
    browserCall(
      (api) =>
        api.GET("/api/scans/{scan_id}/compare", {
          params: {
            path: { scan_id: scanId },
            query: { with: withId, ...(withSlug ? { with_slug: withSlug } : {}) },
          },
        }),
      { slug: slug ?? undefined },
    )
      .then((result) => live && setData(result))
      .catch((error: unknown) => {
        if (!live) return;
        if (error instanceof ApiError && error.status === 404) {
          setProblem(
            "One of these scans was not found, or this link does not include its share code.",
          );
        } else if (error instanceof ApiError && error.status === 422) {
          setProblem(error.message);
        } else {
          setProblem("The comparison could not be loaded right now. Try again shortly.");
        }
      });
    return () => {
      live = false;
    };
  }, [scanId, withId, slug, withSlug]);

  const back = (
    <Link href={scanHref(scanId, slug)} className="underline underline-offset-4">
      Back to the scan
    </Link>
  );
  const message = withId ? problem : "Choose a scan to compare with.";
  return (
    <div className="py-10">
      <p className="font-mono text-sm text-ink-soft">Compare scans of</p>
      <h1 className="font-display text-4xl font-semibold break-all">
        {data ? host(data.later.start_url) : "What changed"}
      </h1>
      <p className="mt-2">{back}</p>
      {message ? (
        <p role="alert" className="mt-6 rounded-sm border border-rejected/50 bg-rejected-soft p-3">
          {message}
        </p>
      ) : data ? (
        <CompareView data={data} />
      ) : (
        <p className="mt-6 text-ink-soft" role="status">
          Loading the comparison…
        </p>
      )}
    </div>
  );
}

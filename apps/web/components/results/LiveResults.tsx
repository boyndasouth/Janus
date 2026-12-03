"use client";

import { useEffect, useState } from "react";

import { browserCall } from "@/lib/browser-api";
import { ApiError } from "@/lib/errors";
import type { Cluster, Report } from "@/lib/types";

import { ResultTabs } from "./ResultTabs";

/** Result tabs on the live page: the report is fetched once the scan has finished. */
export function LiveResults({
  scanId,
  slug,
  clusters,
  final,
  onExpired,
}: {
  scanId: string;
  slug: string;
  clusters: Cluster[] | null;
  final: boolean;
  onExpired?: () => void;
}) {
  const [report, setReport] = useState<Report | null>(null);
  const [state, setState] = useState<"ready" | "pending" | "unavailable">("pending");

  useEffect(() => {
    if (!final) return;
    let cancelled = false;
    browserCall(
      (api) => api.GET("/api/scans/{scan_id}/report", { params: { path: { scan_id: scanId } } }),
      { slug },
    )
      .then((r) => {
        if (cancelled) return;
        setReport(r.report);
        setState("ready");
      })
      .catch((e: unknown) => {
        if (!cancelled) setState(e instanceof ApiError && e.code === "report_not_ready" ? "pending" : "unavailable");
      });
    return () => {
      cancelled = true;
    };
  }, [final, scanId, slug]);

  return <ResultTabs clusters={clusters ?? []} report={report} reportState={state} onExpired={onExpired} />;
}

"use client";

import * as Tabs from "@radix-ui/react-tabs";
import { useEffect, useState } from "react";

import { FILE, TABS, TAG } from "@/lib/copy/inspection";
import type { Cluster, Report } from "@/lib/types";

import { DownloadPdf } from "./DownloadPdf";
import { FixList } from "./FixList";
import { IssueList } from "./IssueList";
import { humanItems, NeedsHuman } from "./NeedsHuman";
import { FileCover, type FileMeta, ReportView } from "./ReportView";

const trigger =
  "min-h-11 border-b-2 border-transparent px-3 text-[0.95rem] font-medium text-ink-soft " +
  "hover:text-ink data-[state=active]:border-ink data-[state=active]:text-ink";

/** Violation tags · Correction notices · Inspector's file · Referred to a human inspector.
 * Radix Tabs: arrow keys move between tabs. Links to #issue-<id> (report refs, referrals)
 * open the tags tab there. `inProgress`: the visit is still open, so an empty list is not a
 * finding yet. */
export function ResultTabs({
  clusters,
  report,
  reportState,
  inProgress = false,
  meta,
  slug,
  onExpired,
}: {
  clusters: Cluster[];
  report: Report | null;
  reportState: "ready" | "pending" | "unavailable";
  inProgress?: boolean;
  meta?: FileMeta;
  /** Share slug, for the PDF download (the owner's token is sent when there is one). */
  slug?: string;
  onExpired?: () => void;
}) {
  const [tab, setTab] = useState("issues");

  useEffect(() => {
    const follow = () => {
      const id = window.location.hash.slice(1);
      if (!id.startsWith("issue-")) return;
      setTab("issues");
      requestAnimationFrame(() => document.getElementById(id)?.focus());
    };
    follow();
    window.addEventListener("hashchange", follow);
    return () => window.removeEventListener("hashchange", follow);
  }, []);

  const fixes = clusters.filter((c) => c.proposals.length > 0).length;
  const human = report?.needs_human.length ?? humanItems(clusters).length;

  return (
    <Tabs.Root value={tab} onValueChange={setTab} className="mt-10">
      <h2 className="sr-only">Results</h2>
      <Tabs.List aria-label="Results" className="flex flex-wrap gap-1 border-b border-rule">
        <Tabs.Trigger value="issues" className={trigger}>
          {TABS.tags} ({clusters.length})
        </Tabs.Trigger>
        <Tabs.Trigger value="fixes" className={trigger}>
          {TABS.notices} ({fixes})
        </Tabs.Trigger>
        <Tabs.Trigger value="report" className={trigger}>
          {TABS.file}
        </Tabs.Trigger>
        <Tabs.Trigger value="human" className={trigger}>
          {TABS.referred} ({human})
        </Tabs.Trigger>
      </Tabs.List>
      <Tabs.Content value="issues" className="pt-6">
        {inProgress && !clusters.length ? (
          <p className="text-ink-soft">{TAG.inProgress}</p>
        ) : (
          <IssueList clusters={clusters} />
        )}
      </Tabs.Content>
      <Tabs.Content value="fixes" className="pt-6">
        <FixList clusters={clusters} onExpired={onExpired} />
      </Tabs.Content>
      <Tabs.Content value="report" className="pt-6">
        {report ? (
          <>
            {meta && (
              <div className="mb-5">
                <DownloadPdf scanId={meta.scanId} slug={slug} createdAt={meta.createdAt} />
              </div>
            )}
            <ReportView report={report} meta={meta} />
          </>
        ) : (
          // No file yet (or it failed to load): the cover and the certificate still show, withheld.
          <div className="max-w-4xl">
            <FileCover meta={meta} referred={null}>
              <p className="text-ink-soft">{reportState === "pending" ? FILE.pending : FILE.unavailable}</p>
            </FileCover>
          </div>
        )}
      </Tabs.Content>
      <Tabs.Content value="human" className="pt-6">
        <NeedsHuman clusters={clusters} report={report} inProgress={inProgress} />
      </Tabs.Content>
    </Tabs.Root>
  );
}

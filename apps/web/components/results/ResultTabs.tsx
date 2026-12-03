"use client";

import * as Tabs from "@radix-ui/react-tabs";
import { useEffect, useState } from "react";

import type { Cluster, Report } from "@/lib/types";

import { FixList } from "./FixList";
import { IssueList } from "./IssueList";
import { NeedsHuman } from "./NeedsHuman";
import { ReportView } from "./ReportView";

const trigger =
  "min-h-11 border-b-2 border-transparent px-3 text-[0.95rem] font-medium text-ink-soft " +
  "hover:text-ink data-[state=active]:border-ink data-[state=active]:text-ink";

/** Issues · Fixes · Report · Needs a human. Radix Tabs: arrow keys move between tabs.
 * Links to #issue-<id> (report refs, needs-a-human items) open the Issues tab there. */
export function ResultTabs({
  clusters,
  report,
  reportState,
  onExpired,
}: {
  clusters: Cluster[];
  report: Report | null;
  reportState: "ready" | "pending" | "unavailable";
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
  const human = report?.needs_human.length ?? clusters.filter((c) => c.status === "needs_human").length;

  return (
    <Tabs.Root value={tab} onValueChange={setTab} className="mt-10">
      <h2 className="sr-only">Results</h2>
      <Tabs.List aria-label="Results" className="flex flex-wrap gap-1 border-b border-rule">
        <Tabs.Trigger value="issues" className={trigger}>Issues ({clusters.length})</Tabs.Trigger>
        <Tabs.Trigger value="fixes" className={trigger}>Fixes ({fixes})</Tabs.Trigger>
        <Tabs.Trigger value="report" className={trigger}>Report</Tabs.Trigger>
        <Tabs.Trigger value="human" className={trigger}>Needs a human ({human})</Tabs.Trigger>
      </Tabs.List>
      <Tabs.Content value="issues" className="pt-6">
        <IssueList clusters={clusters} />
      </Tabs.Content>
      <Tabs.Content value="fixes" className="pt-6">
        <FixList clusters={clusters} onExpired={onExpired} />
      </Tabs.Content>
      <Tabs.Content value="report" className="pt-6">
        {report ? (
          <ReportView report={report} />
        ) : (
          <p className="text-ink-soft">
            {reportState === "pending"
              ? "The report is written when the scan finishes."
              : "The report could not be loaded."}
          </p>
        )}
      </Tabs.Content>
      <Tabs.Content value="human" className="pt-6">
        <NeedsHuman clusters={clusters} report={report} />
      </Tabs.Content>
    </Tabs.Root>
  );
}

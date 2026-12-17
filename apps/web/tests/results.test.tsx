import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { AttrChangeView, DiffView } from "@/components/results/DiffView";
import { FixList } from "@/components/results/FixList";
import { ResultTabs } from "@/components/results/ResultTabs";
import type { Cluster, Proposal } from "@/lib/types";

const verification = (status: "verified" | "rejected") => ({
  status,
  reason: status === "verified" ? "targeted findings are gone" : "axe:label still fails",
  violations_before: 1,
  violations_after: status === "verified" ? 0 : 1,
  new_violations: [],
  checks: [{ page_index: 0, check: "axe:label", before: 1, after: status === "verified" ? 0 : 1, determinate: true, detail: "" }],
  warnings: [],
  evidence_urls: [],
});

const proposal = (attempt: number, status: "verified" | "rejected"): Proposal => ({
  id: `p${attempt}`,
  attempt,
  patch_type: "html",
  before_html: null,
  after_html: null,
  css: null,
  rationale: "Wrap the input in a label.",
  wcag_sc: ["1.3.1"],
  edits: [{ page_index: 0, selector: "#email", kind: "html", before_html: '<input id="email">', after_html: '<label>Email <input id="email"></label>', set: {}, remove: [] }],
  verification: verification(status),
});

const cluster: Cluster = {
  id: "c1",
  title: "Form fields missing labels",
  root_cause: null,
  wcag_sc: ["1.3.1"],
  impact: "critical",
  source_agents: "auditor",
  page_count: 1,
  pages: ["http://site.test/"],
  selectors: ["#email"],
  priority: 1,
  status: "fixed_verified",
  status_reason: null,
  findings: [],
  proposals: [proposal(1, "rejected"), proposal(2, "verified")],
};

describe("DiffView", () => {
  it("is a table with Condition found / Correction made headers and marked changes", () => {
    render(<DiffView caption="Edit 1" before="<div>Save</div>" after="<button>Save</button>" />);
    const table = screen.getByRole("table", { name: "Edit 1" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Condition found",
      "Correction made",
    ]);
    // explicit roles survive the stacked (display: block) phone layout
    expect(within(table).getAllByRole("cell")).toHaveLength(2);
    expect(table.querySelectorAll("td[role=cell] [aria-hidden=true]")).toHaveLength(2);
    expect(table.querySelector("del")?.textContent).toContain("div");
    expect(table.querySelector("ins")?.textContent).toContain("button");
  });

  it("lists attribute changes as added or removed", () => {
    render(<AttrChangeView caption="Edit 1" before="<img src=x>" set={{ alt: "A kayak" }} remove={["title"]} />);
    expect(screen.getAllByRole("columnheader")[1]!.textContent).toBe("Correction made: attribute changes");
    expect(screen.getByText('alt="A kayak"').tagName).toBe("INS");
    expect(screen.getByText("title").tagName).toBe("DEL");
  });
});

describe("FixList", () => {
  it("shows the latest attempt's verdict first and keeps earlier attempts", () => {
    render(<FixList clusters={[cluster]} />);
    expect(screen.getByText("Re-inspected: passed")).toBeTruthy();
    expect(screen.getByText("1 earlier attempt (failed re-inspection and redrafted)")).toBeTruthy();
    expect(screen.getAllByRole("list", { name: "Re-inspection checklist" })).toHaveLength(2);
    // not a landmark: one region per attempt would repeat the same name (axe landmark-unique)
    expect(screen.queryAllByRole("region", { name: "Re-inspection checklist" })).toHaveLength(0);
  });

  it("is a correction notice naming the same tag number as the Issues tab", () => {
    const second: Cluster = { ...cluster, id: "c2", title: "Second", priority: 0, proposals: [] };
    render(<FixList clusters={[cluster, second]} />);
    const notice = screen.getByRole("article", { name: cluster.title });
    expect(notice.textContent).toContain("Correction notice");
    expect(notice.textContent).toContain("Form JNS-7");
    // `second` has the higher priority, so it is tag 01 and this one is tag 02
    expect(within(notice).getByRole("link", { name: "Tag No. 02" }).getAttribute("href")).toBe(`#issue-${cluster.id}`);
  });

  it("says each checklist line's state in words", () => {
    render(<FixList clusters={[cluster]} />);
    const latest = screen.getAllByRole("list", { name: "Re-inspection checklist" })[0]!;
    const lines = within(latest).getAllByRole("listitem").map((li) => li.textContent);
    expect(lines.every((l) => /: (Cleared|Reduced|Not cleared|Undetermined)/.test(l ?? ""))).toBe(true);
  });
});

describe("checkState", () => {
  const c = (before: number, after: number, determinate = true) =>
    ({ check: "axe:label", before, after, determinate, detail: "", page_index: 0 }) as const;
  it("names every state", async () => {
    const { checkState } = await import("@/components/results/labels");
    expect(checkState(c(3, 0))).toEqual({ word: "Cleared", counts: "3 → 0" });
    expect(checkState(c(3, 1))).toEqual({ word: "Reduced", counts: "3 → 1" });
    expect(checkState(c(3, 3))).toEqual({ word: "Not cleared", counts: "3 → 3" });
    expect(checkState(c(1, 2))).toEqual({ word: "Not cleared", counts: "1 → 2" });
    expect(checkState(c(3, 0, false))).toEqual({ word: "Undetermined", counts: null });
  });
});

describe("ResultTabs", () => {
  it("switches tabs with the arrow keys", async () => {
    render(<ResultTabs clusters={[cluster]} report={null} reportState="pending" />);
    const issues = screen.getByRole("tab", { name: "Violation tags (1)" });
    expect(issues.getAttribute("aria-selected")).toBe("true");
    await userEvent.click(issues);
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Correction notices (1)" }).getAttribute("aria-selected")).toBe("true");
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("tabpanel").textContent).toContain("the file is written when the visit closes");
  });
});

describe("an issue status the page doesn't know", () => {
  it("shows a black stamp with the status spelled out instead of crashing", async () => {
    const { IssueList } = await import("@/components/results/IssueList");
    const newer = { ...cluster, status: "some_new_status" } as unknown as Cluster;
    render(<IssueList clusters={[newer]} />);
    expect(screen.getByText("some new status")).toBeTruthy();
    expect(screen.getByRole("heading", { name: cluster.title })).toBeTruthy();
  });
});

describe("a partly fixed issue", () => {
  const partly: Cluster = {
    ...cluster,
    status: "partly_fixed",
    status_reason: "fix verified for label; still open: label-title-only: no automatic fix yet",
    findings: [
      { evidence_id: "e1", kind: "label", page_index: 0, status: "verified", reason: "the finding is gone after the patch" },
      { evidence_id: "e2", kind: "label-title-only", page_index: 0, status: "not_attempted", reason: "no automatic fix yet" },
    ],
  };

  it("lists each finding with its own outcome on the Issues tab", async () => {
    const { IssueList } = await import("@/components/results/IssueList");
    render(<IssueList clusters={[partly]} />);
    expect(screen.getByText("Partly corrected")).toBeTruthy();
    expect(screen.getByText("Referred to human inspector")).toBeTruthy();
    const list = screen.getByRole("list", { name: "Findings on this tag" });
    const items = within(list).getAllByRole("listitem").map((li) => li.textContent);
    expect(items).toEqual([
      "Re-inspected: passedlabelthe finding is gone after the patch",
      "No correction attemptedlabel-title-onlyno automatic fix yet",
    ]);
  });

  it("puts only the open findings on the Needs a human tab, and counts it", async () => {
    const { NeedsHuman } = await import("@/components/results/NeedsHuman");
    render(<NeedsHuman clusters={[partly, cluster]} report={null} />);
    expect(screen.getByText("Partly corrected; still open: label-title-only: no automatic fix yet")).toBeTruthy();
    expect(screen.queryByText(/label: the finding is gone/)).toBeNull();
    render(<ResultTabs clusters={[partly, cluster]} report={null} reportState="pending" />);
    expect(screen.getByRole("tab", { name: "Referred to a human inspector (1)" })).toBeTruthy();
  });

  it("says on the Fixes tab why a verified fix did not settle the whole issue", () => {
    render(<FixList clusters={[partly]} />);
    expect(screen.getByText(/Issue: Partly corrected\./)).toBeTruthy();
  });
});

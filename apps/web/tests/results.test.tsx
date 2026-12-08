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
  it("is a table with Before/After column headers and marked changes", () => {
    render(<DiffView caption="Edit 1" before="<div>Save</div>" after="<button>Save</button>" />);
    const table = screen.getByRole("table", { name: "Edit 1" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Before", "After"]);
    expect(table.querySelector("del")?.textContent).toContain("div");
    expect(table.querySelector("ins")?.textContent).toContain("button");
  });

  it("lists attribute changes as added or removed", () => {
    render(<AttrChangeView caption="Edit 1" before="<img src=x>" set={{ alt: "A kayak" }} remove={["title"]} />);
    expect(screen.getByText('alt="A kayak"').tagName).toBe("INS");
    expect(screen.getByText("title").tagName).toBe("DEL");
  });
});

describe("FixList", () => {
  it("shows the latest attempt's verdict first and keeps earlier attempts", () => {
    render(<FixList clusters={[cluster]} />);
    expect(screen.getByText("Verified")).toBeTruthy();
    expect(screen.getByText(/1 earlier attempt/)).toBeTruthy();
    expect(screen.getAllByRole("table", { name: "Checks re-run in the browser" })).toHaveLength(2);
  });
});

describe("ResultTabs", () => {
  it("switches tabs with the arrow keys", async () => {
    render(<ResultTabs clusters={[cluster]} report={null} reportState="pending" />);
    const issues = screen.getByRole("tab", { name: "Issues (1)" });
    expect(issues.getAttribute("aria-selected")).toBe("true");
    await userEvent.click(issues);
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Fixes (1)" }).getAttribute("aria-selected")).toBe("true");
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("tabpanel").textContent).toContain("The report is written when the scan finishes.");
  });
});

describe("an issue status the page doesn't know", () => {
  it("shows a neutral badge with the status spelled out instead of crashing", async () => {
    const { IssueList } = await import("@/components/results/IssueList");
    const newer = { ...cluster, status: "some_new_status" } as unknown as Cluster;
    render(<IssueList clusters={[newer]} />);
    expect(screen.getByText("some new status")).toBeTruthy();
    expect(screen.getByRole("heading", { name: cluster.title })).toBeTruthy();
  });
});

import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { ReportView } from "@/components/results/ReportView";
import { ResultTabs } from "@/components/results/ResultTabs";

import { meta, report, reportStates, someCluster } from "./report-fixtures";

afterEach(cleanup);

const WITHHELD = "Withheld — pending human inspection";
const NEVER = [/\bissued\b(?<!never issued)/i, /\bgranted\b/i, /\bapproved\b/i, /passed inspection/i];

/** The certificate box: a region named "Certificate of Occupancy", stamped withheld. */
function certificate(): HTMLElement {
  const box = screen.getByRole("region", { name: "Certificate of Occupancy" });
  const stamp = within(box).getByText(WITHHELD);
  expect(stamp.className).toContain("stamp");
  expect(stamp.className).toContain("stamp-red");
  expect(box.textContent).toContain("this certificate is never issued by a machine");
  for (const re of NEVER) expect(box.textContent).not.toMatch(re);
  return box;
}

describe("the Certificate of Occupancy is withheld on every inspector's file", () => {
  it.each(reportStates().map((s) => [s.name, s.report] as const))("%s", (_name, r) => {
    render(<ReportView report={r} meta={meta} />);
    const box = certificate();
    const referred = r.needs_human.length;
    expect(box.textContent).toContain(
      referred === 0 ? "No issue was referred in this visit." : `${referred} issue${referred === 1 ? "" : "s"} referred to a human inspector.`,
    );
  });

  it("is withheld even when every issue held on re-inspection and the score went up", () => {
    const allClear = reportStates().find((s) => s.name.startsWith("every issue"))!.report;
    expect(allClear.needs_human).toHaveLength(0);
    expect(allClear.score_after! > allClear.score_before!).toBe(true);
    render(<ReportView report={allClear} meta={meta} />);
    expect(certificate().textContent).toContain(WITHHELD);
  });

  it.each([
    ["pending", "the file is written when the visit closes"],
    ["unavailable", "could not be loaded"],
  ] as const)("is withheld while the file is %s", async (state, text) => {
    render(<ResultTabs clusters={[someCluster()]} report={null} reportState={state} meta={meta} />);
    await userEvent.click(screen.getByRole("tab", { name: "Inspector's file" }));
    await screen.findByText(new RegExp(text));
    const box = certificate();
    // no count while there is no file: only the standing rule
    expect(box.textContent).not.toMatch(/referred to a human inspector\./);
  });

  it("puts the case number and premises on the cover sheet", () => {
    render(<ReportView report={report()} meta={meta} />);
    const file = screen.getByRole("article", { name: "Inspector's file" });
    expect(file.textContent).toContain("JNS-26-3F9A12C4");
    expect(file.textContent).toContain("site.test");
  });

  it("names the narrative by where its wording came from", () => {
    render(<ReportView report={report()} />);
    expect(
      screen.getByRole("heading", { name: "Inspector's narrative (machine-drafted, reviewed by the honesty check)" }),
    ).toBeTruthy();
    cleanup();
    render(<ReportView report={report({ origin: "deterministic" })} />);
    expect(screen.getByRole("heading", { name: "Standard findings" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "§4 What automated testing cannot tell you" })).toBeTruthy();
  });
});

describe("an inspection still under way", () => {
  it("does not say no violations were found before detection finished", () => {
    render(<ResultTabs clusters={[]} report={null} reportState="pending" inProgress />);
    expect(screen.getByRole("tabpanel").textContent).toBe("No violation tags yet: the inspection is still under way.");
  });

  it("says no violations were found once the visit is closed", () => {
    render(<ResultTabs clusters={[]} report={null} reportState="unavailable" />);
    expect(screen.getByRole("tabpanel").textContent).toContain("No violations were found");
  });
});

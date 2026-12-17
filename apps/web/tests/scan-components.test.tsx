import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AgentList } from "@/components/scan/AgentList";
import { ScoreCard } from "@/components/scan/ScoreCard";
import { groupByStep, limitGroups, Timeline } from "@/components/scan/Timeline";
import { initialState, reduceScan } from "@/lib/events/reduce";

import { SAMPLES, sequence, step } from "./event-samples";

vi.mock("@/lib/use-reduced-motion", () => ({ useReducedMotion: () => true }));

describe("Timeline", () => {
  it("groups events under their step, newest step first", () => {
    const events = sequence(SAMPLES["scan.started"], step("detect"), SAMPLES["tool.finished"],
                            step("verify_fixes"), SAMPLES["verify.finished"]);  // prettier-ignore
    render(<Timeline events={events} titles={{}} />);
    const headings = screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(headings).toEqual(["Verifying fixes", "Detecting problems", "Starting"]);
  });

  it("shows the newest events and reveals older ones on request", async () => {
    const many = sequence(...Array.from({ length: 30 }, () => SAMPLES["page.detected"]));
    render(<Timeline events={many} titles={{}} />);
    expect(screen.getAllByText(/finding/)).toHaveLength(16);
    await userEvent.click(screen.getByRole("button", { name: "Show 14 earlier events" }));
    expect(screen.getAllByText(/finding/)).toHaveLength(30);
  });

  it("limits across groups", () => {
    const item = (id: number) => ({ id, ts: "", line: { kind: "info" as const, text: "x" } });
    const groups = groupByStep([item(1), { id: 2, ts: "", line: { kind: "step", text: "S" } }, item(3)]);
    expect(limitGroups(groups.reverse(), 1)).toMatchObject({ hidden: 1 });
  });

  it("speaks the status word that the icon shows", () => {
    render(<Timeline events={sequence(SAMPLES["scan.failed"])} titles={{}} />);
    expect(screen.getByText(/Problem:/).className).toContain("sr-only");
  });
});

describe("ScoreCard", () => {
  it("shows both scores in boxes, the difference as a stamp and the counts in words", () => {
    render(<ScoreCard before={31} after={96} counts={{ verified: 3, partly_fixed: 1, rejected: 0, needs_human: 1 }} finished />);
    const card = screen.getByRole("region", { name: "Inspection scorecard" });
    const terms = within(card).getAllByRole("term").map((t) => t.textContent);
    expect(terms).toEqual(["Score at initial inspection", "Score at re-inspection"]);
    expect(within(card).getAllByRole("definition").map((d) => d.textContent)).toEqual(["31", "96"]);
    const stamp = within(card).getByText("+65 points");
    expect(stamp.className).toContain("stamp-ledger");
    expect(within(card).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "3 re-inspected: passed",
      "1 partly corrected",
      "0 re-inspected: failed",
      "1 referred to a human",
    ]);
    expect(screen.getByText(/not a statement that the site meets a standard/)).toBeTruthy();
  });

  it("stamps a drop in red and no change in black, always in words", () => {
    const counts = { verified: 0, rejected: 1, needs_human: 0 };
    const { unmount } = render(<ScoreCard before={80} after={72} counts={counts} finished />);
    expect(screen.getByText("−8 points").className).toContain("stamp-red");
    unmount();
    render(<ScoreCard before={80} after={80} counts={counts} finished />);
    expect(screen.getByText("No change").className).toContain("stamp-ink");
  });

  it("explains a missing re-inspection score", () => {
    render(<ScoreCard before={50} after={null} counts={{ verified: 0, rejected: 1, needs_human: 0 }} finished />);
    expect(screen.getByText(/No re-inspection score/)).toBeTruthy();
    expect(screen.queryByText(/points|No change/)).toBeNull();
  });
});

describe("AgentList", () => {
  it("lists every agent once with its state (the drawn graph is aria-hidden)", () => {
    const state = sequence(step("detect"), SAMPLES["agent.failed"]).reduce(reduceScan, initialState());
    render(<AgentList agents={state.agents} notes={state.notes} />);
    const route = screen.getByRole("list", { name: "Inspection route" });
    const stops = Array.from(route.children).map((li) => li.firstElementChild?.textContent);
    expect(stops).toEqual([
      "I. Detect: needs attention",
      "II. Triage: not yet",
      "III. Draft corrections: not yet",
      "IV. Re-inspect: not yet",
      "V. File report: not yet",
    ]);
    const items = Array.from(route.querySelectorAll("ul > li")).map((li) => li.textContent);
    expect(items).toHaveLength(10);
    expect(items).toContain("Keyboard Navigator: working");
    expect(items).toContain(
      "Screen Reader Simulator: needs attention. The AI providers could not be reached.",
    );
  });
});


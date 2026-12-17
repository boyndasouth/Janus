import { render, screen } from "@testing-library/react";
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
  it("shows before and after with counts in words", () => {
    render(<ScoreCard before={31} after={96} counts={{ verified: 3, rejected: 0, needs_human: 1 }} finished />);
    expect(screen.getByText("31")).toBeTruthy();
    expect(screen.getByText("96")).toBeTruthy();
    expect(screen.getByText("3 verified")).toBeTruthy();
    expect(screen.getByText("1 need a person")).toBeTruthy();
    expect(screen.getByText(/not a statement that the site meets a standard/)).toBeTruthy();
  });

  it("explains a missing after-score", () => {
    render(<ScoreCard before={50} after={null} counts={{ verified: 0, rejected: 1, needs_human: 0 }} finished />);
    expect(screen.getByText(/No after-score/)).toBeTruthy();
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


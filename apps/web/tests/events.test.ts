import { afterEach, describe, expect, it, vi } from "vitest";

import { Announcer } from "@/lib/events/announcer";
import { describeEvent } from "@/lib/events/describe";
import { endScan, fixCounts, initialState, reduceScan } from "@/lib/events/reduce";
import type { ScanEvent } from "@/lib/types";

import { SAMPLES, sequence, step } from "./event-samples";

const BANNED = /compliant|fully accessible|ada certified/i;
const replay = (events: ScanEvent[]) => events.reduce(reduceScan, initialState());

describe("describeEvent", () => {
  it.each(Object.entries(SAMPLES))("%s gives a plain sentence or nothing", (_type, event) => {
    const line = describeEvent(event, { c1: "Missing labels" });
    if (line) {
      expect(line.text.length).toBeGreaterThan(3);
      expect(line.text).not.toMatch(BANNED);
      expect(line.text).not.toMatch(/undefined|null|\[object/);
      expect(line.text).not.toMatch(/Error\b|Exception\b|Traceback/);
    }
  });

  it("names issues by title and pages by path", () => {
    expect(describeEvent(SAMPLES["verify.finished"], { c1: "Missing labels" })?.text).toBe(
      "Verifier: fix #1 for “Missing labels” verified (violations 2 → 0).",
    );
    expect(describeEvent(SAMPLES["tool.finished"])?.text).toBe(
      "Keyboard Navigator: 12 focus stops on /contact, 1 issue.",
    );
  });

  it("says when a re-scan reuses the earlier scan's pages", () => {
    const sample = SAMPLES["crawl.planned"];
    const again = { ...sample, payload: { ...sample.payload, origin: "previous_scan" } } as ScanEvent;
    expect(describeEvent(again)?.text).toBe("Re-scan: auditing the same 2 pages as the earlier scan: site.test, /contact.");
  });

  it("says when the keyboard walk stopped at its time limit", () => {
    const sample = SAMPLES["tool.finished"];
    const early = { ...sample, payload: { ...sample.payload, ended_by: "time_limit" } } as ScanEvent;
    expect(describeEvent(early)?.text).toBe(
      "Keyboard Navigator: 12 focus stops on /contact, 1 issue. The walk stopped early at its time limit (a very large page).",
    );
  });

  it("tells a declined retry apart from a rejected one", () => {
    const declined = { ...SAMPLES["fix.retry"], payload: { cluster_ids: ["c2", "c3"], reason: "declined" } } as ScanEvent;
    expect(describeEvent(declined)?.text).toBe("Issues the Fix Author declined go once to the next AI model (2 issues).");
    expect(describeEvent(SAMPLES["fix.retry"])?.text).toBe("Rejected fixes go back to the Fix Author with the reason (1 issue).");
  });

  it("hides chatty events", () => {
    for (const type of ["tool.started", "agent.started", "agent.finished", "step.finished"] as const) {
      expect(describeEvent(SAMPLES[type])).toBeNull();
    }
  });

  it("tolerates payload fields missing from older rows", () => {
    const old = { ...SAMPLES["scan.finished"], payload: { status: "completed" } } as unknown as ScanEvent;
    expect(describeEvent(old)?.text).toBe("Scan completed: 0 fixes verified.");
  });
});

describe("reduceScan", () => {
  it("lights up each step's agents and the hand-off edges", () => {
    let state = replay(sequence(SAMPLES["scan.started"], step("plan"), step("plan", true), step("detect")));
    expect(state.agents.crawl_planner).toBe("done");
    expect(state.agents.keyboard_navigator).toBe("active");
    expect(state.agents.auditor).toBe("active");
    expect(state.activeEdges).toContain("crawl_planner-keyboard_navigator");
    state = reduceScan(state, { ...step("detect", true), id: 99 });
    expect(state.agents.keyboard_navigator).toBe("done");
    expect(state.activeEdges).toEqual([]);
  });

  it("follows the retry loop back to the Fix Author", () => {
    const state = replay(
      sequence(step("author_fixes"), step("author_fixes", true), step("verify_fixes"),
               step("verify_fixes", true), step("author_fixes")),  // prettier-ignore
    );
    expect(state.agents.fix_author).toBe("active");
    expect(state.activeEdges).toEqual(["verifier-fix_author"]);
  });

  it("keeps a failed agent marked after its step finishes", () => {
    const state = replay(sequence(step("detect"), SAMPLES["agent.failed"], step("detect", true)));
    expect(state.agents.screen_reader_simulator).toBe("attention");
    expect(state.notes.screen_reader_simulator).toBe("The AI providers could not be reached.");
  });

  it("counts the latest verdict per issue", () => {
    const rejected = { ...SAMPLES["verify.finished"], payload: { ...SAMPLES["verify.finished"].payload, cluster_id: "c2", status: "rejected" } } as ScanEvent;
    const state = replay(sequence(SAMPLES["verify.finished"], rejected, SAMPLES["fix.needs_human"]));
    expect(fixCounts(state)).toEqual({ verified: 1, partly_fixed: 0, rejected: 0, needs_human: 1 });
  });

  it("counts a partly fixed issue on its own, not as verified", () => {
    const state = replay(sequence(SAMPLES["verify.finished"], SAMPLES["fix.partly_fixed"]));
    expect(fixCounts(state)).toEqual({ verified: 0, partly_fixed: 1, rejected: 0, needs_human: 0 });
    expect(describeEvent(SAMPLES["fix.partly_fixed"], { c1: "Missing labels" })?.text).toBe(
      "“Missing labels” is partly fixed: the fix was verified for label; still open for a person: label-title-only.",
    );
  });

  it("takes scores and the final status from scan.finished, failures from scan.failed", () => {
    const done = replay(sequence(SAMPLES["scan.started"], step("detect"), SAMPLES["scan.finished"]));
    expect(done).toMatchObject({ status: "completed", scoreBefore: 31, scoreAfter: 96 });
    expect(done.agents.auditor).toBe("done");
    const failed = replay(sequence(SAMPLES["scan.started"], SAMPLES["scan.failed"]));
    expect(failed).toMatchObject({ status: "failed", failure: "The scan failed unexpectedly." });
  });

  it("ignores replayed events and uses the stream's end status as a fallback", () => {
    const events = sequence(SAMPLES["scan.started"], SAMPLES["verify.finished"]);
    const state = replay([...events, ...events]);
    expect(state.lastId).toBe(2);
    expect(endScan(state, "partial").status).toBe("partial");
  });

  it("records AI unavailability for the banner", () => {
    expect(replay(sequence(SAMPLES["ai.unavailable"])).aiUnavailable).toBe(
      "The AI providers could not be reached.",
    );
  });
});

describe("Announcer", () => {
  afterEach(() => vi.useRealTimers());

  it("speaks milestones and batches verification results", () => {
    vi.useFakeTimers();
    const said: string[] = [];
    const a = new Announcer((m) => said.push(m), 5000);
    const [started, v1] = sequence(SAMPLES["scan.started"], SAMPLES["verify.finished"]);
    a.push(started!);
    a.push(SAMPLES["tool.finished"]); // not spoken
    a.push(v1!);
    a.push({ ...v1!, payload: { ...SAMPLES["verify.finished"].payload, status: "rejected" } } as ScanEvent);
    expect(said).toEqual(["Scan started."]);
    vi.advanceTimersByTime(5000);
    expect(said).toEqual(["Scan started.", "1 fix verified, 1 rejected."]);
    a.push(SAMPLES["scan.finished"]);
    expect(said.at(-1)).toBe("Scan finished: 3 fixes verified. Score 31 to 96.");
  });

  it("flushes pending results before the final message", () => {
    vi.useFakeTimers();
    const said: string[] = [];
    const a = new Announcer((m) => said.push(m), 5000);
    a.push(SAMPLES["verify.finished"]);
    a.push(SAMPLES["scan.failed"]);
    expect(said).toEqual(["1 fix verified.", "Scan failed. The scan failed unexpectedly."]);
  });
});

/** The case file cabinet (dashboard): one folder per inspection, plain semantics underneath. */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { scanSummary } from "./report-fixtures";

const browserCall = vi.fn();
vi.mock("@/lib/browser-api", () => ({ browserCall: (...args: unknown[]) => browserCall(...args) }));

const { ScanHistory } = await import("@/components/dashboard/ScanHistory");

const A = "3f9a12c4-0000-4000-8000-000000000001";
const B = "7b2e0d19-0000-4000-8000-000000000002";

beforeEach(() => browserCall.mockReset());

describe("ScanHistory (case file cabinet)", () => {
  it("lists one folder article per case, named by its premises", () => {
    render(
      <ScanHistory
        first={{
          items: [
            scanSummary(A),
            scanSummary(B, { start_url: "https://other.test/", status: "partial", rescan_of: A, score_after: null }),
          ],
          next_before: null,
        }}
      />,
    );
    const list = screen.getByRole("list", { name: "Case files, newest first" });
    const folders = within(list).getAllByRole("article");
    expect(folders).toHaveLength(2);
    expect(within(list).getByRole("article", { name: "site.test" })).toBe(folders[0]);
    screen.getByRole("heading", { level: 2, name: "other.test" });

    const first = within(folders[0]!);
    first.getByText(/Case No\. JNS-26-3F9A12C4/);
    expect(first.getByText("Inspection completed").classList.contains("stamp")).toBe(true);
    expect(first.getByText("Premises").nextElementSibling?.textContent).toBe("https://site.test/forms/apply");
    expect(first.getByText("Automated score").nextElementSibling?.textContent).toBe("31 → 96");
    expect(first.getByRole("link", { name: "Open file, JNS-26-3F9A12C4" }).getAttribute("href")).toBe(`/scan/${A}`);
    expect(first.getByRole("link", { name: /^True copy \(share link\)/ }).getAttribute("href")).toBe("/r/slug-3f9a");
    expect(first.queryByRole("link", { name: /^Compare/ })).toBeNull();

    const second = within(folders[1]!);
    second.getByText("Inspection completed: partial");
    expect(second.getByText("Automated score").nextElementSibling?.textContent).toBe("31 → –");
    second.getByRole("link", { name: /^Compare with the earlier visit/ });
  });

  it("is never a table any more, and never a landmark per folder", () => {
    const { container } = render(<ScanHistory first={{ items: [scanSummary(A), scanSummary(B)], next_before: null }} />);
    expect(container.querySelector("table")).toBeNull();
    expect(screen.queryAllByRole("region")).toHaveLength(0);
  });

  it("says the cabinet is empty and links to the application form", () => {
    render(<ScanHistory first={{ items: [], next_before: null }} />);
    screen.getByText(/The cabinet is empty/);
    expect(screen.getByRole("link", { name: /File an application/ }).getAttribute("href")).toBe("/");
  });

  it("opens the next drawer and reports a failure as an alert", async () => {
    browserCall.mockResolvedValueOnce({ items: [scanSummary(B)], next_before: null });
    render(<ScanHistory first={{ items: [scanSummary(A)], next_before: "cursor" }} />);
    await userEvent.click(screen.getByRole("button", { name: "Open the next drawer (older cases)" }));
    expect(await screen.findAllByRole("article")).toHaveLength(2);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("shows an alert when older cases fail to load", async () => {
    browserCall.mockRejectedValueOnce(new Error("offline"));
    render(<ScanHistory first={{ items: [scanSummary(A)], next_before: "cursor" }} />);
    await userEvent.click(screen.getByRole("button", { name: /next drawer/ }));
    expect((await screen.findByRole("alert")).textContent).toBe("Older cases could not be loaded. Try again.");
  });
});

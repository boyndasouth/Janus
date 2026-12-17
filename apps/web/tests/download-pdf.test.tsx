import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/errors";

import { meta, report } from "./report-fixtures";

const browserCall = vi.fn();
vi.mock("@/lib/browser-api", () => ({ browserCall: (...args: unknown[]) => browserCall(...args) }));

const { DownloadPdf, pdfFileName } = await import("@/components/results/DownloadPdf");
const { ResultTabs } = await import("@/components/results/ResultTabs");

const SCAN = "1a2b3c4d-0000-4000-8000-000000000000";
let clicked: HTMLAnchorElement[] = [];

beforeEach(() => {
  browserCall.mockReset();
  clicked = [];
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:pdf"), revokeObjectURL: vi.fn() }));
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    clicked.push(this);
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("DownloadPdf", () => {
  it("asks the API for the PDF with the share slug and saves it under the case number", async () => {
    const get = vi.fn();
    browserCall.mockImplementation(async (call: (api: unknown) => unknown, options: unknown) => {
      call({ GET: get });
      expect(options).toEqual({ slug: "share-slug-123" });
      return new Blob(["%PDF-1.4"], { type: "application/pdf" });
    });
    render(<DownloadPdf scanId={SCAN} slug="share-slug-123" createdAt="2026-12-08T09:30:00Z" />);
    const button = screen.getByRole("button", { name: "Download the file as PDF" });
    expect(button.getAttribute("aria-describedby")).toBeTruthy();
    await userEvent.click(button);
    expect(get).toHaveBeenCalledWith("/api/scans/{scan_id}/report.pdf", {
      params: { path: { scan_id: SCAN } },
      parseAs: "blob",
    });
    expect(clicked).toHaveLength(1);
    expect(clicked[0]!.download).toBe("janus-inspectors-file-JNS-26-1A2B3C4D.pdf");
    expect(clicked[0]!.download).toBe(pdfFileName(SCAN, "2026-12-08T09:30:00Z"));
    expect(screen.getByRole("status").textContent).toBe("PDF downloaded.");
  });

  it("stays focusable while preparing and ignores a second click", async () => {
    let finish: (b: Blob) => void = () => {};
    browserCall.mockImplementation(() => new Promise<Blob>((resolve) => (finish = resolve)));
    render(<DownloadPdf scanId={SCAN} />);
    const button = screen.getByRole("button", { name: "Download the file as PDF" });
    await userEvent.click(button);
    expect(button.getAttribute("aria-disabled")).toBe("true");
    expect(button.hasAttribute("disabled")).toBe(false);
    expect(screen.getByRole("status").textContent).toContain("Preparing the PDF");
    await userEvent.click(button);
    expect(browserCall).toHaveBeenCalledTimes(1);
    finish(new Blob(["%PDF"]));
    await screen.findByText("PDF downloaded.");
  });

  it("shows the API's message in an alert and can be tried again", async () => {
    browserCall.mockRejectedValueOnce(
      new ApiError(429, "rate_limited", "A new PDF counts toward the limit of 3 scans per hour per visitor, which is reached. Try again later.", 1200),
    );
    render(<DownloadPdf scanId={SCAN} />);
    const button = screen.getByRole("button", { name: "Download the file as PDF" });
    await userEvent.click(button);
    expect((await screen.findByRole("alert")).textContent).toContain("limit of 3 scans per hour");
    expect(button.getAttribute("aria-disabled")).toBe("false");
    expect(clicked).toHaveLength(0);
    browserCall.mockResolvedValueOnce(new Blob(["%PDF"]));
    await userEvent.click(button);
    await screen.findByText("PDF downloaded.");
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("the inspector's file tab", () => {
  async function openFile() {
    await userEvent.click(screen.getByRole("tab", { name: "Inspector's file" }));
  }

  it("offers the PDF once the file exists", async () => {
    render(<ResultTabs clusters={[]} report={report()} reportState="ready" meta={meta} slug="s" />);
    await openFile();
    expect(screen.getByRole("button", { name: "Download the file as PDF" })).toBeTruthy();
  });

  it("offers no PDF while the file is pending", async () => {
    render(<ResultTabs clusters={[]} report={null} reportState="pending" meta={meta} slug="s" />);
    await openFile();
    expect(screen.queryByRole("button", { name: "Download the file as PDF" })).toBeNull();
  });
});

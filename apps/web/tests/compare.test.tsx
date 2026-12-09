import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/errors";
import type { ComparedFinding, CompareResponse, ScanSummary } from "@/lib/types";

const push = vi.fn();
const browserCall = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
  usePathname: () => "/",
}));
vi.mock("@/lib/browser-api", () => ({ browserCall: (...args: unknown[]) => browserCall(...args) }));

const { CompareView } = await import("@/components/compare/CompareView");
const { CompareLoader } = await import("@/components/compare/CompareLoader");
const { RescanActions, compareHref } = await import("@/components/scan/RescanActions");

beforeEach(() => {
  push.mockReset();
  browserCall.mockReset();
});

const scan = (id: string, over: Partial<ScanSummary> = {}): ScanSummary => ({
  id,
  start_url: "https://a.gov/",
  status: "completed",
  page_budget: 2,
  score_before: 60,
  score_after: 80,
  tokens_used: 0,
  error: null,
  is_example: false,
  share_slug: `slug-${id}`,
  created_at: "2026-12-09T10:00:00Z",
  started_at: null,
  finished_at: null,
  rescan_of: null,
  comparable: true,
  ...over,
});

const finding = (kind: string, selectors: string[], over: Partial<ComparedFinding> = {}): ComparedFinding => ({
  page_url: "https://a.gov/",
  source: "axe",
  kind,
  wcag_sc: ["1.4.3"],
  impact: "serious",
  selectors,
  instances: selectors.length,
  count_only: false,
  ...over,
});

const none = { counts: { no_longer_detected: 0, new: 0, still_detected: 0 }, no_longer_detected: [], new: [], still_detected: [] };

const data: CompareResponse = {
  earlier: scan("a", { score_before: 55, created_at: "2026-12-01T10:00:00Z" }),
  later: scan("b", { score_before: 70, rescan_of: "a" }),
  pages_compared: ["https://a.gov/"],
  pages_not_compared: [{ url: "https://a.gov/blog", earlier: "audited", later: "not_audited" }],
  checked: {
    counts: { no_longer_detected: 2, new: 1, still_detected: 12 },
    no_longer_detected: [finding("color-contrast", ["#a", "#b"])],
    new: [finding("label", ["#email"], { wcag_sc: ["4.1.2"] })],
    still_detected: [finding("image-alt", ["#hero"], { instances: 12, count_only: true })],
  },
  may_differ: {
    ...none,
    counts: { no_longer_detected: 1, new: 0, still_detected: 0 },
    no_longer_detected: [finding("alt_not_descriptive", ["#logo"], { source: "vision" })],
  },
};

describe("CompareView", () => {
  it("shows both scores, the three groups and never says fixed", () => {
    const { container } = render(<CompareView data={data} />);
    expect(screen.getByText("55")).toBeTruthy();
    expect(screen.getByText("70")).toBeTruthy();
    const gone = screen.getAllByRole("region", { name: /No longer detected/ })[0]!;
    expect(within(gone).getByText("color-contrast")).toBeTruthy();
    expect(within(gone).getByText("#a")).toBeTruthy();
    expect(screen.getAllByRole("region", { name: /^New/ })[0]!.textContent).toContain("label");
    expect(screen.getByText(/counted: a scan listed only some/)).toBeTruthy();
    expect(container.textContent).not.toMatch(/\bfixed\b/i);
    expect(container.textContent).toMatch(/not applied to your site/);
  });

  it("keeps AI-influenced findings apart, behind a disclosure", async () => {
    render(<CompareView data={data} />);
    const differ = screen.getByRole("region", { name: "Findings that can differ between runs" });
    const summary = within(differ).getByText(/Show them \(1 no longer detected/);
    expect(within(differ).getByText("alt_not_descriptive")).toBeTruthy();
    await userEvent.click(summary);
    expect(summary.closest("details")?.open).toBe(true);
  });

  it("lists pages that were not compared, and why", () => {
    render(<CompareView data={data} />);
    const pages = screen.getByRole("region", { name: "Pages not compared" });
    expect(pages.textContent).toContain("https://a.gov/blog");
    expect(pages.textContent).toContain("Earlier: audited. Later: not audited.");
  });

  it("hides the may-differ section when there is nothing in it", () => {
    render(<CompareView data={{ ...data, may_differ: none, pages_not_compared: [] }} />);
    expect(screen.queryByRole("region", { name: "Findings that can differ between runs" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Pages not compared" })).toBeNull();
  });
});

describe("CompareLoader", () => {
  it("passes both share codes and shows the API's explanation for a 422", async () => {
    browserCall.mockRejectedValue(
      new ApiError(422, "scan_predates_comparison", "One of these scans was made before findings were stored."),
    );
    render(<CompareLoader scanId="b" withId="a" slug="sb" withSlug="sa" />);
    expect((await screen.findByRole("alert")).textContent).toContain("made before findings were stored");
    const [, options] = browserCall.mock.calls[0] as [unknown, { slug?: string }];
    expect(options.slug).toBe("sb");
  });

  it("asks for a scan to compare with when none is given", () => {
    render(<CompareLoader scanId="b" withId={null} slug={null} withSlug={null} />);
    expect(screen.getByRole("alert").textContent).toBe("Choose a scan to compare with.");
    expect(browserCall).not.toHaveBeenCalled();
  });
});

describe("RescanActions", () => {
  it("starts a re-scan of the same URL and carries the earlier share code", async () => {
    browserCall.mockResolvedValue({ scan_id: "new", share_slug: "s2" });
    render(<RescanActions summary={scan("a")} slug="s1" earlierSlug={null} />);
    await userEvent.click(screen.getByRole("button", { name: "Scan again" }));
    expect(push).toHaveBeenCalledWith("/scan/new?slug=s2&earlier_slug=s1");
    expect(screen.queryByRole("link", { name: "Compare with the earlier scan" })).toBeNull();
  });

  it("links a re-scan to the comparison with both share codes", () => {
    render(<RescanActions summary={scan("b", { rescan_of: "a" })} slug="sb" earlierSlug="sa" />);
    const link = screen.getByRole("link", { name: "Compare with the earlier scan" });
    expect(link.getAttribute("href")).toBe("/scan/b/compare?with=a&slug=sb&with_slug=sa");
  });

  it("shows nothing until the scan has finished, and explains a refused re-scan", async () => {
    const { rerender } = render(<RescanActions summary={scan("a", { status: "running" })} slug="s" earlierSlug={null} />);
    expect(screen.queryByRole("button", { name: "Scan again" })).toBeNull();
    browserCall.mockRejectedValue(new ApiError(429, "rate_limited", "Limit of 3 new scans per hour per visitor reached."));
    rerender(<RescanActions summary={scan("a")} slug="s" earlierSlug={null} />);
    await userEvent.click(screen.getByRole("button", { name: "Scan again" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Limit of 3");
  });

  it("builds owner links without share codes", () => {
    expect(compareHref({ id: "b", slug: null }, { id: "a", slug: null })).toBe("/scan/b/compare?with=a");
  });
});

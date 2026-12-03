import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/errors";

const push = vi.fn();
const browserCall = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
  usePathname: () => "/",
}));
vi.mock("@/lib/use-session", () => ({ useSession: () => null }));
vi.mock("@/lib/browser-api", () => ({ browserCall: (...args: unknown[]) => browserCall(...args) }));

const { ScanForm } = await import("@/components/landing/ScanForm");

beforeEach(() => {
  push.mockReset();
  browserCall.mockReset();
});

describe("ScanForm", () => {
  it("asks for an address when the field is empty, next to the field", async () => {
    render(<ScanForm />);
    await userEvent.click(screen.getByRole("button", { name: "Scan" }));
    const field = screen.getByLabelText("Website address");
    expect(field).toHaveProperty("ariaInvalid", "true");
    expect(field.getAttribute("aria-describedby")).toContain(
      screen.getByText("Enter the address of the site to scan.").parentElement!.id,
    );
    expect(document.activeElement).toBe(field);
    expect(browserCall).not.toHaveBeenCalled();
  });

  it("adds https:// and opens the live view with the share slug", async () => {
    browserCall.mockResolvedValue({ scan_id: "abc", share_slug: "s l/ug" });
    render(<ScanForm />);
    await userEvent.type(screen.getByLabelText("Website address"), "example.gov");
    await userEvent.click(screen.getByRole("button", { name: "Scan" }));
    expect(push).toHaveBeenCalledWith("/scan/abc?slug=s%20l%2Fug");
  });

  it("shows a URL rejection next to the field and keeps what was typed", async () => {
    browserCall.mockRejectedValue(new ApiError(422, "blocked_ip", "That address is private."));
    render(<ScanForm />);
    const field = screen.getByLabelText("Website address");
    await userEvent.type(field, "http://10.0.0.1/");
    await userEvent.click(screen.getByRole("button", { name: "Scan" }));
    expect(await screen.findByText("That address is private.")).toBeTruthy();
    expect((field as HTMLInputElement).value).toBe("http://10.0.0.1/");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("announces the rate limit as an alert with the wait and a sign-in offer", async () => {
    browserCall.mockRejectedValue(new ApiError(429, "rate_limited", "Too many.", 600));
    render(<ScanForm />);
    await userEvent.type(screen.getByLabelText("Website address"), "https://a.gov/");
    await userEvent.click(screen.getByRole("button", { name: "Scan" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Hourly scan limit reached. Try again in about 10 minutes.");
    expect(alert.textContent).toContain("Signed-in users can run 10 scans an hour.");
    expect(screen.getByRole("button", { name: /Sign in for more/ })).toBeTruthy();
  });

  it("caps the page choice at 5 when signed out", () => {
    render(<ScanForm />);
    const options = screen.getByLabelText("Pages to audit").querySelectorAll("option");
    expect(options).toHaveLength(5);
  });
});

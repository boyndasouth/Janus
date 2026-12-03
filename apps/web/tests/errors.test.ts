import { describe, expect, it } from "vitest";

import { ApiError, scanErrorView, toApiError } from "@/lib/errors";

const response = (status: number, headers: Record<string, string> = {}) =>
  new Response(null, { status, headers });

describe("toApiError", () => {
  it("reads {error: {code, message}} and Retry-After", () => {
    const error = toApiError(response(429, { "Retry-After": "120" }), {
      error: { code: "rate_limited", message: "Too many scans." },
    });
    expect(error).toMatchObject({ status: 429, code: "rate_limited", retryAfter: 120 });
    expect(error.message).toBe("Too many scans.");
  });

  it("never shows a non-JSON body (e.g. a proxy's HTML 502)", () => {
    const error = toApiError(response(502), "<html>Bad gateway</html>");
    expect(error.code).toBe("unavailable");
    expect(error.message).not.toContain("html");
  });
});

describe("scanErrorView", () => {
  it("puts URL rejections next to the field, with the API's message", () => {
    const view = scanErrorView(new ApiError(422, "blocked_ip", "That address is private."), false);
    expect(view).toEqual({ where: "field", message: "That address is private." });
  });

  it("turns validation errors into a plain field message", () => {
    const view = scanErrorView(new ApiError(422, "validation_error", "url: field required"), false);
    expect(view.where).toBe("field");
    expect(view.message).toMatch(/full web address/);
  });

  it("explains the rate limit with the wait and a sign-in hint", () => {
    const view = scanErrorView(new ApiError(429, "rate_limited", "x", 3519), false);
    expect(view).toMatchObject({ where: "page", hint: "Signed-in users can run 10 scans an hour." });
    expect(view.message).toBe("Hourly scan limit reached. Try again in about 59 minutes.");
    expect(scanErrorView(new ApiError(429, "rate_limited", "x", 30), true).hint).toBeUndefined();
  });

  it("explains a full queue", () => {
    const view = scanErrorView(new ApiError(503, "queue_full", "x", 120), false);
    expect(view.message).toBe("Janus is busy right now. Try again in about 2 minutes.");
  });
});

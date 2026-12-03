import { describe, expect, it } from "vitest";

import { requestOrigin } from "@/lib/origin";

const request = (headers: Record<string, string>) => ({
  headers: new Headers(headers),
  nextUrl: new URL("http://0.0.0.0:3000/auth/callback"),
});

describe("requestOrigin", () => {
  it("uses the Host header, not the bind address", () => {
    expect(requestOrigin(request({ host: "localhost:3000" }))).toBe("http://localhost:3000");
  });
  it("prefers forwarded headers (Vercel)", () => {
    const origin = requestOrigin(
      request({ host: "internal", "x-forwarded-host": "janus.app", "x-forwarded-proto": "https" }),
    );
    expect(origin).toBe("https://janus.app");
  });
});

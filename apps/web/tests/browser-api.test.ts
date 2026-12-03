import { afterEach, describe, expect, it, vi } from "vitest";

import { type BrowserAuth, browserCall } from "@/lib/browser-api";
import { ApiError } from "@/lib/errors";

const BASE = "http://api.test";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const invalidToken = () => json(401, { error: { code: "invalid_token", message: "Bad token." } });
const queue = () => json(200, { queued: 0, running: 0, max_concurrent: 1, poll_delay_s: 0.5 });

function fakeAuth(token?: string, refreshed?: string) {
  const auth = {
    token: vi.fn(async () => token),
    refresh: vi.fn(async () => refreshed),
    dropLocal: vi.fn(async () => undefined),
  } satisfies BrowserAuth;
  return auth;
}

function authHeaders(fetchMock: ReturnType<typeof vi.fn>): (string | null)[] {
  return fetchMock.mock.calls.map(([request]) => (request as Request).headers.get("Authorization"));
}

afterEach(() => vi.unstubAllGlobals());

describe("browserCall", () => {
  it("sends the bearer token and the share slug", async () => {
    const fetchMock = vi.fn(async (_request: Request) => queue());
    vi.stubGlobal("fetch", fetchMock);
    await browserCall((api) => api.GET("/api/queue"), {
      auth: fakeAuth("t1"),
      slug: "s1",
      baseUrl: BASE,
    });
    const request = fetchMock.mock.calls[0]![0];
    expect(request.headers.get("Authorization")).toBe("Bearer t1");
    expect(request.headers.get("X-Share-Slug")).toBe("s1");
  });

  it("refreshes a rejected token once", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(invalidToken()).mockResolvedValueOnce(queue());
    vi.stubGlobal("fetch", fetchMock);
    const auth = fakeAuth("old", "new");
    await browserCall((api) => api.GET("/api/queue"), { auth, baseUrl: BASE });
    expect(authHeaders(fetchMock)).toEqual(["Bearer old", "Bearer new"]);
    expect(auth.dropLocal).not.toHaveBeenCalled();
  });

  it("drops the local session and retries anonymously when refreshing fails", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(invalidToken()).mockResolvedValueOnce(queue());
    vi.stubGlobal("fetch", fetchMock);
    const auth = fakeAuth("old", undefined);
    await browserCall((api) => api.GET("/api/queue"), { auth, baseUrl: BASE });
    expect(authHeaders(fetchMock)).toEqual(["Bearer old", null]);
    expect(auth.dropLocal).toHaveBeenCalledOnce();
  });

  it("throws ApiError with the code for other errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => json(404, { error: { code: "not_found", message: "Scan not found." } })),
    );
    const call = browserCall((api) => api.GET("/api/queue"), { auth: fakeAuth(), baseUrl: BASE });
    await expect(call).rejects.toMatchObject({ code: "not_found", status: 404 });
    await expect(call).rejects.toBeInstanceOf(ApiError);
  });

  it("maps network failures to a plain ApiError", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("fetch failed"))));
    const call = browserCall((api) => api.GET("/api/queue"), { auth: fakeAuth(), baseUrl: BASE });
    await expect(call).rejects.toMatchObject({ code: "network" });
  });
});

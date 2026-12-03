import { describe, expect, it } from "vitest";

import { assertPublicEnvIsSafe, secretReason } from "@/lib/env-guard";

const jwt = (claims: object) =>
  ["e30", btoa(JSON.stringify(claims)).replace(/=+$/, ""), "sig"].join(".");

describe("assertPublicEnvIsSafe", () => {
  it("accepts the publishable key and URLs", () => {
    expect(() =>
      assertPublicEnvIsSafe({
        NEXT_PUBLIC_SUPABASE_URL: "https://x.supabase.co",
        NEXT_PUBLIC_SUPABASE_ANON_KEY: "sb_publishable_abc",
        NEXT_PUBLIC_API_URL: "http://localhost:8000",
      }),
    ).not.toThrow();
    expect(secretReason(jwt({ role: "anon" }))).toBeUndefined();
  });

  it("refuses a secret key in a NEXT_PUBLIC_ variable", () => {
    expect(() => assertPublicEnvIsSafe({ NEXT_PUBLIC_SUPABASE_ANON_KEY: "sb_secret_abc" })).toThrow(
      /NEXT_PUBLIC_SUPABASE_ANON_KEY looks like a Supabase secret key/,
    );
    expect(() =>
      assertPublicEnvIsSafe({ NEXT_PUBLIC_SUPABASE_ANON_KEY: jwt({ role: "service_role" }) }),
    ).toThrow(/role service_role/);
  });

  it("refuses the secret key under its own name", () => {
    expect(() => assertPublicEnvIsSafe({ SUPABASE_SERVICE_ROLE_KEY: "anything" })).toThrow(
      /must not receive the Supabase secret key/,
    );
  });
});

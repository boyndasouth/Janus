import { describe, expect, it } from "vitest";

import { safeNext } from "@/lib/safe-next";

describe("safeNext", () => {
  it.each([
    ["/dashboard", "/dashboard"],
    ["/scan/abc?slug=x#fixes", "/scan/abc?slug=x#fixes"],
    [null, "/"],
    ["https://evil.example/", "/"],
    ["//evil.example/", "/"],
    [String.raw`/\evil.example/`, "/"],
    ["dashboard", "/"],
  ])("%s -> %s", (input, expected) => {
    expect(safeNext(input)).toBe(expected);
  });
});

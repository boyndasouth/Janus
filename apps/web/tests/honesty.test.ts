import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

/** CLAUDE.md rule 9: product copy never says these (same list as the API's honesty gate). */
const BANNED = [/\bcompliant\b/i, /fully[\s-]+accessible/i, /ada[\s-]+certified/i, /\bcompliance\b(?! reporter)/i];

const root = path.resolve(import.meta.dirname, "..");

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name);
    if (statSync(full).isDirectory()) return files(full);
    return /\.(tsx?|css)$/.test(name) && name !== "api.ts" ? [full] : [];
  });
}

describe("product copy", () => {
  it.each(["app", "components", "lib"])("%s/ never uses banned claims", (dir) => {
    const hits = files(path.join(root, dir)).flatMap((file) =>
      readFileSync(file, "utf8")
        .split("\n")
        .flatMap((line, n) => (BANNED.some((re) => re.test(line)) ? [`${path.relative(root, file)}:${n + 1}: ${line.trim()}`] : [])),
    );
    expect(hits).toEqual([]);
  });
});

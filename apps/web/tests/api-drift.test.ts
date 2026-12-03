import { readFileSync } from "node:fs";
import path from "node:path";

import openapiTS, { astToString } from "openapi-typescript";
import { describe, expect, it } from "vitest";

const root = path.resolve(import.meta.dirname, "..");

describe("generated API types", () => {
  it("lib/api.ts matches apps/api/openapi.json (run `npm run gen:api`)", async () => {
    const schema = readFileSync(path.join(root, "../api/openapi.json"), "utf8");
    const generated = astToString(await openapiTS(schema));
    const committed = readFileSync(path.join(root, "lib/api.ts"), "utf8");
    const body = (text: string) => text.slice(text.indexOf("export interface paths"));
    expect(body(committed)).toBe(body(generated));
  });
});

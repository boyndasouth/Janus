import { unstable_cache } from "next/cache";

import { serverCall } from "./server-api";
import type { ScanSummary } from "./types";

/** Example scans for the landing page. Cached for 5 minutes in Next's data cache (it persists
 * across deployments on Vercel). A failed fetch throws inside the cache, so it is never stored:
 * while the API is down or restarting, visitors keep seeing the last examples that loaded. */
const cachedExamples = unstable_cache(
  async (): Promise<ScanSummary[]> => serverCall((api) => api.GET("/api/examples")),
  ["landing-examples"],
  { revalidate: 300 },
);

export async function exampleScans(): Promise<ScanSummary[]> {
  try {
    return await cachedExamples();
  } catch {
    return []; // nothing cached yet and the API is down: the page still renders
  }
}

import { STAMPS } from "@/lib/copy/inspection";

import type { Ink } from "./Stamp";

/** The stamp for a scan's status (docs/DESIGN_INSPECTION.md §4). Plain data, so server pages
 * (the share page) and client components (the live page) share it. */
export const SCAN_STATUS: Record<string, { ink: Ink; word: string }> = {
  queued: { ink: "ink", word: STAMPS.queued },
  running: { ink: "ledger", word: STAMPS.running },
  completed: { ink: "ink", word: STAMPS.completed },
  partial: { ink: "ink", word: STAMPS.partial },
  failed: { ink: "red", word: STAMPS.failedScan },
};

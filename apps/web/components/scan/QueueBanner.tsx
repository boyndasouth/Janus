import type { ScanSummary } from "@/lib/types";

function wait(seconds: number | null | undefined): string {
  if (seconds == null) return "";
  if (seconds < 60) return " · starts in under a minute";
  return ` · starts in about ${Math.round(seconds / 60)} min`;
}

/** Shown while the scan is queued. role=status: re-read only when the text changes. */
export function QueueBanner({ summary }: { summary: ScanSummary }) {
  const position = summary.queue_position;
  return (
    <p role="status" className="rounded-sm border border-accent/50 bg-accent-soft px-4 py-3">
      {position
        ? `In line: #${position}${wait(summary.estimated_start_seconds)}.`
        : "Waiting for a worker to start this scan."}
    </p>
  );
}

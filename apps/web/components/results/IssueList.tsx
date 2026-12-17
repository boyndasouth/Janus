import { TAG } from "@/lib/copy/inspection";
import type { Cluster } from "@/lib/types";

import { byPriority } from "./labels";
import { ViolationTag } from "./ViolationTag";

export function IssueList({ clusters }: { clusters: Cluster[] }) {
  if (!clusters.length) {
    return <p className="text-ink-soft">{TAG.none}</p>;
  }
  return (
    <ul className="grid gap-x-6 gap-y-10 pt-6 md:grid-cols-2">
      {[...clusters].sort(byPriority).map((c, n) => (
        <ViolationTag key={c.id} cluster={c} number={n + 1} />
      ))}
    </ul>
  );
}

"""Evidence retention (SPEC §7): delete anonymous scans' screenshots after N days.

Runs daily from the worker (arq cron). Objects are found by listing each scan's prefix, so a
screenshot uploaded before a failed row write is removed too; the rows then drop their paths.
"""

from __future__ import annotations

import logging
from typing import Any

from janus.core.storage import StorageError, SupabaseStorage

log = logging.getLogger(__name__)


async def purge_anonymous_evidence(pool: Any, storage: SupabaseStorage, *, days: int) -> int:
    """Remove screenshots of anonymous scans older than `days`. Returns objects deleted."""
    rows = await pool.fetch(
        """
        select s.id::text as id
          from public.scans s
         where s.user_id is null and not s.is_example
           and s.created_at < now() - make_interval(days => $1)
           and exists (select 1 from public.issue_clusters c
                         join public.fix_proposals p on p.cluster_id = c.id
                         join public.verifications v on v.proposal_id = p.id
                        where c.scan_id = s.id and v.evidence <> '[]'::jsonb)
        """,
        days,
    )
    deleted = 0
    for row in rows:
        scan_id: str = row["id"]
        try:
            paths = await storage.list_prefix(scan_id)
            await storage.delete(paths)
        except StorageError as exc:
            log.warning("evidence purge failed for scan %s: %s", scan_id, exc)
            continue
        await pool.execute(
            """
            update public.verifications v
               set evidence = '[]'::jsonb, evidence_url = null
              from public.fix_proposals p
              join public.issue_clusters c on c.id = p.cluster_id
             where v.proposal_id = p.id and c.scan_id = $1::uuid
            """,
            scan_id,
        )
        deleted += len(paths)
    return deleted

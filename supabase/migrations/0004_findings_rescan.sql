-- Re-scan comparison (DECISIONS.md "Re-scan comparison"): every detected finding, one row
-- each, so two scans of the same site can be compared by code (rule, page, element) instead of
-- by AI-made clusters, whose titles and grouping change between runs. And the scan a re-scan
-- repeats, whose pages it audits again.
--
-- Safe on existing data: older scans simply have no findings rows (they can't be compared).

create table public.findings (
  id          uuid primary key default gen_random_uuid(),
  scan_id     uuid not null references public.scans (id) on delete cascade,
  evidence_id text not null,   -- the flow's id, e.g. axe:p0:image-alt (unique within a scan)
  page_index  int not null,
  page_url    text not null,   -- normalized (crawl.normalize_url)
  source      text not null check (source in ('axe', 'aria', 'keyboard', 'vision')),
  kind        text not null,   -- axe rule id, or the aria / keyboard / vision kind
  confidence  text not null check (confidence in ('violation', 'candidate', 'best_practice')),
  wcag_sc     text[] not null default '{}'::text[],
  impact      text check (impact in ('minor', 'moderate', 'serious', 'critical')),
  selectors   jsonb not null default '[]'::jsonb,
  instances   int not null default 1 check (instances >= 0),
  cluster_ref text,            -- issue_clusters.ref it was grouped into, if any
  constraint findings_scan_evidence_key unique (scan_id, evidence_id)
);
create index findings_scan_idx on public.findings (scan_id);

alter table public.findings enable row level security;

create policy findings_owner_select on public.findings
  for select to authenticated
  using (exists (select 1 from public.scans s
                 where s.id = scan_id and s.user_id = (select auth.uid())));

-- findings_recorded: this scan's findings were stored (a scan with no findings rows is then
-- clean, not one that predates this migration).
alter table public.scans
  add column rescan_of uuid null references public.scans (id) on delete set null,
  add column findings_recorded boolean not null default false;

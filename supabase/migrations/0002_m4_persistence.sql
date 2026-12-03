-- Milestone 4: full scan persistence, the 24h URL cache, and worker heartbeats.
--
-- Rows written by the worker are keyed by the flow's own ids (`ref`: cluster "c3", proposal
-- "c3-a1"), so every write is an idempotent upsert that can be repeated after a partial failure.
-- `detail` / `edits` / `checks` keep the full Pydantic models; the plain columns stay the
-- queryable summary from SPEC §7.
--
-- Safe on existing data: only CLI test rows exist before this migration. Column type changes
-- convert existing values (a single text SC becomes a one-element array).

-- scans: cache key, timing, liveness ------------------------------------------------------------
alter table public.scans
  add column normalized_url text,
  add column started_at     timestamptz,
  add column heartbeat_at   timestamptz;

update public.scans set normalized_url = start_url where normalized_url is null;
alter table public.scans alter column normalized_url set not null;

drop index if exists public.scans_url_created_idx;
create index scans_cache_idx on public.scans (normalized_url, created_at desc);
create index scans_status_created_idx on public.scans (status, created_at);  -- queue position

-- pages ------------------------------------------------------------------------------------------
alter table public.pages
  add column page_index         int,
  add column status             text not null default 'audited'
                                  check (status in ('audited', 'not_audited')),
  add column not_audited_reason text;

update public.pages p
   set page_index = sub.n
  from (select id, row_number() over (partition by scan_id order by id) - 1 as n
          from public.pages) sub
 where p.id = sub.id and p.page_index is null;
alter table public.pages alter column page_index set not null;
alter table public.pages add constraint pages_scan_page_index_key unique (scan_id, page_index);

-- issue_clusters ---------------------------------------------------------------------------------
alter table public.issue_clusters
  add column ref    text,
  add column detail jsonb not null default '{}'::jsonb;

update public.issue_clusters set ref = id::text where ref is null;
alter table public.issue_clusters alter column ref set not null;
alter table public.issue_clusters
  add constraint issue_clusters_scan_ref_key unique (scan_id, ref);

-- A cluster can map to several success criteria (or none for best practice: never invented).
alter table public.issue_clusters
  alter column wcag_sc type text[]
    using case when wcag_sc is null then '{}'::text[] else array[wcag_sc] end,
  alter column wcag_sc set default '{}'::text[],
  alter column wcag_sc set not null;

-- fix_proposals ----------------------------------------------------------------------------------
alter table public.fix_proposals
  add column ref     text,
  add column edits   jsonb not null default '[]'::jsonb,
  add column wcag_sc text[] not null default '{}'::text[];

update public.fix_proposals set ref = id::text where ref is null;
alter table public.fix_proposals alter column ref set not null;
alter table public.fix_proposals
  add constraint fix_proposals_cluster_attempt_key unique (cluster_id, attempt);

-- The Fix Author's patch types are html | css | attr (attribute edits, ARIA or native).
alter table public.fix_proposals drop constraint if exists fix_proposals_patch_type_check;
update public.fix_proposals set patch_type = 'attr' where patch_type = 'aria_attr';
alter table public.fix_proposals
  add constraint fix_proposals_patch_type_check check (patch_type in ('html', 'css', 'attr'));

-- verifications ----------------------------------------------------------------------------------
alter table public.verifications
  add column reason   text,
  add column checks   jsonb not null default '[]'::jsonb,
  add column warnings jsonb not null default '[]'::jsonb,
  add column evidence jsonb not null default '[]'::jsonb;  -- Storage object paths

alter table public.verifications
  add constraint verifications_proposal_key unique (proposal_id);

-- CurbCut initial schema (SPEC §7).
--
-- Access model:
--   * The API and worker use the service role (bypasses RLS). The API enforces
--     share-slug access itself, because RLS cannot see a slug carried in a URL.
--   * Signed-in users (role `authenticated`) may read their own scans and children directly.
--   * `anon` has no direct table access (no policies => RLS denies everything).

create table public.scans (
  id                uuid primary key default gen_random_uuid(),
  user_id           uuid null references auth.users (id) on delete set null,
  start_url         text not null,
  status            text not null default 'queued'
                      check (status in ('queued', 'running', 'completed', 'failed', 'partial')),
  page_budget       int not null check (page_budget between 1 and 50),
  score_before      int check (score_before between 0 and 100),
  score_after       int check (score_after between 0 and 100),
  tokens_used       int not null default 0 check (tokens_used >= 0),
  cost_estimate_usd numeric(10, 4) not null default 0,
  error             text,
  is_example        boolean not null default false,
  share_slug        text not null unique,
  created_at        timestamptz not null default now(),
  finished_at       timestamptz
);
create index scans_user_created_idx on public.scans (user_id, created_at desc);
create index scans_url_created_idx on public.scans (start_url, created_at desc);  -- 24h cache

create table public.pages (
  id                  uuid primary key default gen_random_uuid(),
  scan_id             uuid not null references public.scans (id) on delete cascade,
  url                 text not null,
  template_guess      text,
  axe_violation_count int not null default 0,
  screenshot_url      text
);
create index pages_scan_idx on public.pages (scan_id);

create table public.issue_clusters (
  id           uuid primary key default gen_random_uuid(),
  scan_id      uuid not null references public.scans (id) on delete cascade,
  title        text not null,
  wcag_sc      text,  -- null for best-practice findings: never invent a criterion
  impact       text check (impact in ('minor', 'moderate', 'serious', 'critical')),
  source_agent text not null,
  page_count   int not null default 1,
  selectors    jsonb not null default '[]'::jsonb,
  priority     int,
  status       text not null default 'open'
                 check (status in ('open', 'fixed_verified', 'needs_human', 'not_attempted'))
);
create index issue_clusters_scan_idx on public.issue_clusters (scan_id);

create table public.fix_proposals (
  id          uuid primary key default gen_random_uuid(),
  cluster_id  uuid not null references public.issue_clusters (id) on delete cascade,
  attempt     int not null default 1 check (attempt >= 1),
  patch_type  text not null check (patch_type in ('html', 'css', 'aria_attr')),
  before_html text,
  after_html  text,
  css         text,
  rationale   text,
  created_at  timestamptz not null default now()
);
create index fix_proposals_cluster_idx on public.fix_proposals (cluster_id);

create table public.verifications (
  id                uuid primary key default gen_random_uuid(),
  proposal_id       uuid not null references public.fix_proposals (id) on delete cascade,
  status            text not null check (status in ('verified', 'rejected', 'needs_human')),
  violations_before int not null,
  violations_after  int not null,
  new_violations    jsonb not null default '[]'::jsonb,
  evidence_url      text,
  created_at        timestamptz not null default now()
);
create index verifications_proposal_idx on public.verifications (proposal_id);

create table public.scan_events (
  id      bigserial primary key,
  scan_id uuid not null references public.scans (id) on delete cascade,
  ts      timestamptz not null default now(),
  type    text not null,
  agent   text not null,
  payload jsonb not null default '{}'::jsonb
);
create index scan_events_scan_id_idx on public.scan_events (scan_id, id);  -- SSE since_id tail

create table public.reports (
  scan_id       uuid primary key references public.scans (id) on delete cascade,
  body          jsonb not null,
  critic_passes int not null default 0
);

-- Row-level security -----------------------------------------------------------------------

alter table public.scans          enable row level security;
alter table public.pages          enable row level security;
alter table public.issue_clusters enable row level security;
alter table public.fix_proposals  enable row level security;
alter table public.verifications  enable row level security;
alter table public.scan_events    enable row level security;
alter table public.reports        enable row level security;

create policy scans_owner_select on public.scans
  for select to authenticated
  using (user_id = (select auth.uid()));

create policy pages_owner_select on public.pages
  for select to authenticated
  using (exists (select 1 from public.scans s
                 where s.id = scan_id and s.user_id = (select auth.uid())));

create policy issue_clusters_owner_select on public.issue_clusters
  for select to authenticated
  using (exists (select 1 from public.scans s
                 where s.id = scan_id and s.user_id = (select auth.uid())));

create policy fix_proposals_owner_select on public.fix_proposals
  for select to authenticated
  using (exists (select 1 from public.issue_clusters c
                 join public.scans s on s.id = c.scan_id
                 where c.id = cluster_id and s.user_id = (select auth.uid())));

create policy verifications_owner_select on public.verifications
  for select to authenticated
  using (exists (select 1 from public.fix_proposals p
                 join public.issue_clusters c on c.id = p.cluster_id
                 join public.scans s on s.id = c.scan_id
                 where p.id = proposal_id and s.user_id = (select auth.uid())));

create policy scan_events_owner_select on public.scan_events
  for select to authenticated
  using (exists (select 1 from public.scans s
                 where s.id = scan_id and s.user_id = (select auth.uid())));

create policy reports_owner_select on public.reports
  for select to authenticated
  using (exists (select 1 from public.scans s
                 where s.id = scan_id and s.user_id = (select auth.uid())));

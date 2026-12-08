-- Issues can be partly fixed: the fix was verified for some findings and the rest need a
-- person (DECISIONS.md §9, per-finding outcomes). Widens the status check from 0001.
alter table public.issue_clusters drop constraint if exists issue_clusters_status_check;
alter table public.issue_clusters
  add constraint issue_clusters_status_check
  check (status in ('open', 'fixed_verified', 'partly_fixed', 'needs_human', 'not_attempted'));

-- Asserts the RLS access model after migrations are applied.
\set ON_ERROR_STOP on

-- Supabase grants table privileges to these roles; RLS is what restricts rows.
grant usage on schema public to anon, authenticated;
grant select on all tables in schema public to anon, authenticated;

insert into auth.users (id) values
  ('00000000-0000-0000-0000-00000000000a'),
  ('00000000-0000-0000-0000-00000000000b');
insert into public.scans (id, user_id, start_url, normalized_url, page_budget, share_slug) values
  ('10000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-00000000000a', 'https://a.test/', 'https://a.test/', 5, 'slug-a'),
  ('10000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-00000000000b', 'https://b.test/', 'https://b.test/', 5, 'slug-b'),
  ('10000000-0000-0000-0000-000000000003', null, 'https://anon.test/', 'https://anon.test/', 5, 'slug-anon');
insert into public.scan_events (scan_id, type, agent)
  select id, 'tool.started', 'auditor' from public.scans;

-- Milestone 4 persistence rows (0002): one cluster -> proposal -> verification per scan.
insert into public.pages (scan_id, page_index, url) select id, 0, start_url from public.scans;
insert into public.issue_clusters (scan_id, ref, title, wcag_sc, source_agent)
  select id, 'c1', 'Form fields without labels', array['1.3.1', '4.1.2'], 'auditor'
    from public.scans;
insert into public.fix_proposals (cluster_id, ref, attempt, patch_type)
  select id, 'c1-a1', 1, 'attr' from public.issue_clusters;
insert into public.verifications (proposal_id, status, violations_before, violations_after)
  select id, 'verified', 2, 0 from public.fix_proposals;

-- Re-scan comparison rows (0004): one finding per scan.
insert into public.findings (scan_id, evidence_id, page_index, page_url, source, kind, confidence)
  select id, 'axe:p0:label', 0, start_url, 'axe', 'label', 'violation' from public.scans;

do $$
declare n int;
begin
  -- user A sees only their own scan and its events
  set local role authenticated;
  perform set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000a', true);
  select count(*) into n from public.scans;
  if n <> 1 then raise exception 'authenticated user A sees % scans, expected 1', n; end if;
  select count(*) into n from public.scan_events;
  if n <> 1 then raise exception 'authenticated user A sees % events, expected 1', n; end if;
  reset role;

  -- ... and only their own persisted children (0002 tables keep the owner policies)
  set local role authenticated;
  perform set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-00000000000a', true);
  select count(*) into n from public.issue_clusters;
  if n <> 1 then raise exception 'user A sees % clusters, expected 1', n; end if;
  select count(*) into n from public.verifications;
  if n <> 1 then raise exception 'user A sees % verifications, expected 1', n; end if;
  select count(*) into n from public.findings;
  if n <> 1 then raise exception 'user A sees % findings, expected 1', n; end if;
  reset role;

  -- anon sees nothing directly (share links go through the API)
  set local role anon;
  perform set_config('request.jwt.claim.sub', '', true);
  select count(*) into n from public.scans;
  if n <> 0 then raise exception 'anon sees % scans, expected 0', n; end if;
  select count(*) into n from public.findings;
  if n <> 0 then raise exception 'anon sees % findings, expected 0', n; end if;
  reset role;

  -- constraint checks
  begin
    insert into public.scans (start_url, normalized_url, page_budget, share_slug, status)
      values ('https://x.test/', 'https://x.test/', 5, 'bad-status', 'done');
    raise exception 'invalid status accepted';
  exception when check_violation then null;
  end;
  begin
    insert into public.fix_proposals (cluster_id, ref, attempt, patch_type)
      select id, 'c1-a2', 2, 'aria_attr' from public.issue_clusters limit 1;
    raise exception 'legacy patch_type aria_attr accepted';
  exception when check_violation then null;
  end;
  begin
    insert into public.issue_clusters (scan_id, ref, title, source_agent)
      values ('10000000-0000-0000-0000-000000000001', 'c1', 'dup', 'auditor');
    raise exception 'duplicate cluster ref accepted';
  exception when unique_violation then null;
  end;
  begin
    insert into public.verifications (proposal_id, status, violations_before, violations_after)
      select id, 'rejected', 2, 2 from public.fix_proposals limit 1;
    raise exception 'second verification for one proposal accepted';
  exception when unique_violation then null;
  end;
  begin
    insert into public.findings (scan_id, evidence_id, page_index, page_url, source, kind,
                                 confidence)
      values ('10000000-0000-0000-0000-000000000001', 'axe:p0:label', 0, 'https://a.test/',
              'axe', 'label', 'violation');
    raise exception 'duplicate finding evidence_id accepted';
  exception when unique_violation then null;
  end;
  -- deleting the scan a re-scan repeats keeps the re-scan
  update public.scans set rescan_of = '10000000-0000-0000-0000-000000000003'
   where id = '10000000-0000-0000-0000-000000000001';
  delete from public.scans where id = '10000000-0000-0000-0000-000000000003';
  select count(*) into n from public.scans
   where id = '10000000-0000-0000-0000-000000000001' and rescan_of is null;
  if n <> 1 then raise exception 're-scan lost or still points at a deleted scan'; end if;
end $$;

\echo RLS_CHECK_OK

-- Asserts the RLS access model after migrations are applied.
\set ON_ERROR_STOP on

-- Supabase grants table privileges to these roles; RLS is what restricts rows.
grant usage on schema public to anon, authenticated;
grant select on all tables in schema public to anon, authenticated;

insert into auth.users (id) values
  ('00000000-0000-0000-0000-00000000000a'),
  ('00000000-0000-0000-0000-00000000000b');
insert into public.scans (id, user_id, start_url, page_budget, share_slug) values
  ('10000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-00000000000a', 'https://a.test/', 5, 'slug-a'),
  ('10000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-00000000000b', 'https://b.test/', 5, 'slug-b'),
  ('10000000-0000-0000-0000-000000000003', null, 'https://anon.test/', 5, 'slug-anon');
insert into public.scan_events (scan_id, type, agent)
  select id, 'tool.started', 'auditor' from public.scans;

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

  -- anon sees nothing directly (share links go through the API)
  set local role anon;
  perform set_config('request.jwt.claim.sub', '', true);
  select count(*) into n from public.scans;
  if n <> 0 then raise exception 'anon sees % scans, expected 0', n; end if;
  reset role;

  -- constraint checks
  begin
    insert into public.scans (start_url, page_budget, share_slug, status)
      values ('https://x.test/', 5, 'bad-status', 'done');
    raise exception 'invalid status accepted';
  exception when check_violation then null;
  end;
end $$;

\echo RLS_CHECK_OK

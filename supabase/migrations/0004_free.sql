-- SpareFlops goes free and open source (see FREE.md).
-- Removes every price, wallet and payout path from the RPC surface, adds fair-use limits,
-- per-address signup limits, reporting and auto-hiding of nodes, public contributor stats,
-- and an owner-only security overview. The ledger and reservations tables stay, unused.

-- ---------------------------------------------------------------- drop the priced RPCs

drop function if exists public.quote_job(text, text, uuid, integer, integer);
drop function if exists public.reserve_ram(text, uuid, integer);
drop function if exists public.get_wallet(text);
drop function if exists public.set_offer(text, text, text, bigint, bigint, bigint);
drop function if exists public.run_job(text, uuid, text, bigint, integer);
drop function if exists public.create_account(text);   -- recreated below with a default name

-- ---------------------------------------------------------------- schema additions

alter table public.nodes add column if not exists hidden boolean not null default false;
alter table public.nodes add column if not exists hidden_reason text;
alter table public.nodes add column if not exists hidden_at timestamptz;

-- One row per account created through the API. Only a salted hash of the address is kept.
create table if not exists public.account_signups (
  id          bigserial primary key,
  account_id  uuid not null references public.accounts(id),
  ip_hash     text,
  created_at  timestamptz not null default now()
);
create index if not exists account_signups_ip_time on public.account_signups(ip_hash, created_at);

create table if not exists public.job_reports (
  id          bigserial primary key,
  job_id      uuid not null unique references public.jobs(id),   -- one report per job
  node_id     uuid not null references public.nodes(id),
  reporter_id uuid not null references public.accounts(id),
  reason      text not null check (reason in ('harmful','wrong_model','spam','other')),
  created_at  timestamptz not null default now()
);
create index if not exists job_reports_node on public.job_reports(node_id);
create index if not exists jobs_buyer_time on public.jobs(buyer_id, created_at);

alter table public.account_signups enable row level security;
alter table public.job_reports     enable row level security;
revoke all on public.account_signups, public.job_reports from anon, authenticated;
revoke all on all sequences in schema public from anon, authenticated;

-- ---------------------------------------------------------------- config

insert into public.app_config(key, value) values
  ('jobs_per_account_day',   '200'),
  ('chars_per_account_day',  '1000000'),
  ('accounts_per_ip_hour',   '20'),
  ('max_queued_per_node',    '20'),
  ('report_hide_threshold',  '3'),
  ('strike_hide_threshold',  '5')
on conflict (key) do nothing;

-- New per-job limits; only overwrite the old defaults, so tuned values survive a re-run.
update public.app_config set value = '20000' where key = 'max_prompt_chars'  and value = '200000'::jsonb;
update public.app_config set value = '2048'  where key = 'max_output_tokens' and value = '8192'::jsonb;

insert into public.app_config(key, value)
values ('ip_hash_salt', to_jsonb(encode(extensions.gen_random_bytes(32), 'hex')))
on conflict (key) do nothing;

update public.app_config
   set value = to_jsonb('Two parties can read this prompt: the volunteer''s machine that runs it, and SpareFlops'' server that passes it along. Prompts are deleted once the job is finished. Don''t send passwords, keys or private data.'::text)
 where key = 'prompt_warning';

update public.app_config set value = 'false' where key in ('real_money', 'test_earnings_payable');

-- ---------------------------------------------------------------- helpers

-- Caller's address from the request headers PostgREST exposes, as a salted hash.
-- cf-connecting-ip is set by Cloudflare (in front of Supabase) and can't be forged by the client;
-- otherwise the first x-forwarded-for hop. Null when called without HTTP headers.
create or replace function public._client_ip_hash() returns text
language plpgsql stable security definer set search_path = public as $$
declare h jsonb; ip text;
begin
  begin
    h := nullif(current_setting('request.headers', true), '')::jsonb;
  exception when others then
    h := null;
  end;
  if h is null then return null; end if;
  ip := nullif(btrim(h ->> 'cf-connecting-ip'), '');
  if ip is null then
    ip := nullif(btrim(split_part(coalesce(h ->> 'x-forwarded-for', ''), ',', 1)), '');
  end if;
  if ip is null then return null; end if;
  return encode(extensions.digest((public._cfg('ip_hash_salt') #>> '{}') || '|' || lower(ip), 'sha256'), 'hex');
end $$;

create or replace function public._queued(p_node_id uuid) returns integer
language sql stable security definer set search_path = public as $$
  select count(*)::integer from public.jobs where node_id = p_node_id and status = 'queued'
$$;

create or replace function public._offer_json(o public.offers, n public.nodes) returns jsonb
language sql stable security definer set search_path = public as $$
  select jsonb_build_object(
    'offer_id', o.id, 'market', o.market, 'model', o.model,
    'node_name', n.name, 'hardware', n.hardware, 'region', n.region, 'os', n.os,
    'backend', n.backend, 'mock', n.backend = 'mock',
    'measured_tps', n.measured_tps, 'sandbox_verified', n.sandbox_verified,
    'canary_pass', n.canary_pass, 'canary_total', n.canary_total,
    'jobs_done', n.jobs_done, 'house', n.house, 'queued', public._queued(n.id),
    'online', public._is_online(n), 'last_seen', n.last_seen)
$$;

-- No balances move any more: release the (zero) hold, delete the prompt.
create or replace function public._refund(p_job_id uuid, p_status text, p_reason text) returns void
language plpgsql security definer set search_path = public as $$
begin
  update public.jobs
     set status = p_status, fail_reason = p_reason, prompt = null, finished_at = now()
   where id = p_job_id and status in ('queued','running');
end $$;

create or replace function public.expire_stale() returns integer
language plpgsql security definer set search_path = public as $$
declare r record; n integer := 0;
begin
  for r in
    select id from public.jobs
     where (status = 'queued'  and created_at < now() - make_interval(secs => public._cfg_int('queued_timeout_seconds')))
        or (status = 'running' and claimed_at < now() - make_interval(secs => public._cfg_int('running_timeout_seconds')))
     for update skip locked
  loop
    perform public._refund(r.id, 'expired', 'timed out before a reply came back');
    n := n + 1;
  end loop;
  return n;
end $$;

create or replace function public._maybe_hide(p_node_id uuid) returns boolean
language plpgsql security definer set search_path = public as $$
declare v_reporters integer; v_strikes integer; v_reason text;
begin
  select count(distinct reporter_id) into v_reporters from public.job_reports where node_id = p_node_id;
  select strikes into v_strikes from public.nodes where id = p_node_id;
  if v_reporters >= public._cfg_int('report_hide_threshold') then
    v_reason := v_reporters || ' people reported replies from this node';
  elsif v_strikes >= public._cfg_int('strike_hide_threshold') then
    v_reason := v_strikes || ' token-count strikes';
  else
    return false;
  end if;
  update public.nodes set hidden = true, hidden_reason = v_reason, hidden_at = now()
   where id = p_node_id and not hidden;
  return true;
end $$;

-- ---------------------------------------------------------------- public RPCs

create or replace function public.create_account(p_display_name text default 'Guest') returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare
  v_key  text := public._new_key('sfb_');
  v_id   uuid;
  v_name text := coalesce(nullif(btrim(p_display_name), ''), 'Guest');
  v_ip   text := public._client_ip_hash();
  v_recent integer;
begin
  if length(v_name) > 60 then
    raise exception 'invalid_name' using hint = 'Display names are 1 to 60 characters.';
  end if;
  if v_ip is not null then
    perform pg_advisory_xact_lock(hashtext('spareflops_signup_' || v_ip));
    select count(*) into v_recent from public.account_signups
     where ip_hash = v_ip and created_at > now() - interval '1 hour';
    if v_recent >= public._cfg_int('accounts_per_ip_hour') then
      raise exception 'too_many_accounts' using hint = 'Too many new accounts from this network in the last hour. Try again later.';
    end if;
  end if;
  insert into public.accounts(display_name, key_hash) values (v_name, public._hash(v_key)) returning id into v_id;
  insert into public.account_signups(account_id, ip_hash) values (v_id, v_ip);
  return jsonb_build_object('account_id', v_id, 'api_key', v_key, 'display_name', v_name,
    'note', 'Keep this key private: it is your SpareFlops account. SpareFlops is free; fair-use limits apply.');
end $$;

create or replace function public.set_offer(p_node_key text, p_market text, p_model text) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare n public.nodes := public._node(p_node_key);
        v_id uuid;
begin
  if p_market not in ('gpu','ram') then
    raise exception 'invalid_market' using hint = 'Market must be gpu or ram.';
  end if;
  if not (public._cfg(p_market || '_models') ? p_model) then
    raise exception 'model_not_allowed' using hint = upper(p_market) || ' models: ' || (public._cfg(p_market || '_models'))::text;
  end if;
  update public.offers set active = false where node_id = n.id and market = p_market and active;
  insert into public.offers(node_id, market, model) values (n.id, p_market, p_model) returning id into v_id;
  return jsonb_build_object('offer_id', v_id, 'market', p_market, 'model', p_model, 'node_id', n.id);
end $$;

create or replace function public.list_offers(p_market text default 'gpu', p_model text default null) returns jsonb
language sql stable security definer set search_path = public as $$
  select coalesce(jsonb_agg(x.j order by x.tps desc nulls last, x.q, x.created_at), '[]'::jsonb)
    from (select public._offer_json(o, n) j, n.measured_tps tps, public._queued(n.id) q, o.created_at
            from public.offers o join public.nodes n on n.id = o.node_id
           where o.active and o.market = coalesce(p_market, 'gpu')
             and (p_model is null or o.model = p_model)
             and not n.hidden and public._is_online(n)) x
$$;

create or replace function public.market_stats() returns jsonb
language sql stable security definer set search_path = public as $$
  select jsonb_build_object(
    'gpu_offers_online', (select count(*) from public.offers o join public.nodes n on n.id=o.node_id
                           where o.active and o.market='gpu' and not n.hidden and public._is_online(n)),
    'ram_offers_online', (select count(*) from public.offers o join public.nodes n on n.id=o.node_id
                           where o.active and o.market='ram' and not n.hidden and public._is_online(n)),
    'nodes_online',      (select count(*) from public.nodes n where not n.hidden and public._is_online(n)),
    'models_online',     (select coalesce(jsonb_agg(distinct o.model), '[]'::jsonb)
                            from public.offers o join public.nodes n on n.id=o.node_id
                           where o.active and not n.hidden and public._is_online(n)),
    'jobs_done',         (select count(*) from public.jobs where status = 'done'),
    'jobs_today',        (select count(*) from public.jobs where status = 'done'
                           and finished_at >= date_trunc('day', now() at time zone 'utc') at time zone 'utc'),
    'tokens_served_total', (select coalesce(sum(coalesce(est_tokens_in,0) + coalesce(est_tokens_out,0)), 0)
                              from public.jobs where status = 'done'),
    'contributors',      (select count(distinct seller_id) from public.jobs where status = 'done'),
    'updated_at', now())
$$;

create or replace function public.run_job(
  p_api_key text, p_prompt text, p_model text default null, p_offer_id uuid default null,
  p_max_output_tokens integer default 512
) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare a public.accounts := public._account(p_api_key);
        o public.offers; n public.nodes;
        v_day timestamptz := date_trunc('day', now() at time zone 'utc') at time zone 'utc';
        v_jobs integer; v_chars bigint; v_id uuid; v_maxq integer := public._cfg_int('max_queued_per_node');
begin
  perform public.expire_stale();
  if p_prompt is null or length(btrim(p_prompt)) = 0 then
    raise exception 'empty_prompt' using hint = 'Send a non-empty prompt.';
  end if;
  if length(p_prompt) > public._cfg_int('max_prompt_chars') then
    raise exception 'prompt_too_long' using hint = 'One prompt can be at most ' || public._cfg_int('max_prompt_chars') || ' characters.';
  end if;
  if p_max_output_tokens is null or p_max_output_tokens < 1 or p_max_output_tokens > public._cfg_int('max_output_tokens') then
    raise exception 'invalid_max_output_tokens' using hint = 'Use 1 to ' || public._cfg_int('max_output_tokens') || ' output tokens.';
  end if;

  -- Fair use, per UTC day.
  perform pg_advisory_xact_lock(hashtext('spareflops_usage_' || a.id::text));
  select count(*), coalesce(sum(prompt_chars), 0) into v_jobs, v_chars
    from public.jobs where buyer_id = a.id and created_at >= v_day;
  if v_jobs >= public._cfg_int('jobs_per_account_day') then
    raise exception 'daily_job_limit' using hint = 'Fair-use limit: ' || public._cfg_int('jobs_per_account_day') || ' jobs per day. It resets at 00:00 UTC.';
  end if;
  if v_chars + length(p_prompt) > public._cfg_int('chars_per_account_day') then
    raise exception 'daily_char_limit' using hint = 'Fair-use limit: ' || public._cfg_int('chars_per_account_day') || ' prompt characters per day. It resets at 00:00 UTC.';
  end if;

  if p_offer_id is not null then
    select o2.* into o from public.offers o2 where o2.id = p_offer_id and o2.active;
    if not found then raise exception 'offer_not_found' using hint = 'That offer is not active. Call find_offers again.'; end if;
    select * into n from public.nodes where id = o.node_id;
    if n.account_id = a.id then
      raise exception 'own_node' using hint = 'That is your own node. Pick another offer or leave offer_id out.';
    end if;
    if n.hidden or not public._is_online(n) then
      raise exception 'offer_offline' using hint = 'That machine is not available. Leave offer_id out to pick another.';
    end if;
    if public._queued(n.id) >= v_maxq then
      raise exception 'node_busy' using hint = 'That machine is busy. Leave offer_id out to pick another.';
    end if;
  else
    if p_model is null then
      raise exception 'model_required' using hint = 'Give a model (see find_offers) or an offer_id.';
    end if;
    select o2.* into o
      from public.offers o2 join public.nodes n2 on n2.id = o2.node_id
     where o2.active and o2.model = p_model and not n2.hidden and public._is_online(n2)
       and n2.account_id <> a.id and public._queued(n2.id) < v_maxq
     order by (o2.market = 'gpu') desc, n2.measured_tps desc nulls last, public._queued(n2.id), o2.created_at
     limit 1;
    if not found then
      raise exception 'no_offer_online' using hint = 'No volunteer machine is free for ' || p_model || ' right now.';
    end if;
    select * into n from public.nodes where id = o.node_id;
  end if;

  insert into public.jobs(buyer_id, seller_id, node_id, offer_id, market, model,
                          prompt, prompt_chars, prompt_sha256, max_output_tokens, max_cost_micro, hold_micro)
  values (a.id, n.account_id, n.id, o.id, o.market, o.model,
          p_prompt, length(p_prompt), encode(extensions.digest(p_prompt, 'sha256'), 'hex'),
          p_max_output_tokens, 0, 0)
  returning id into v_id;

  return jsonb_build_object('job_id', v_id, 'status', 'queued', 'model', o.model,
    'offer', public._offer_json(o, n), 'max_output_tokens', p_max_output_tokens,
    'est_tokens_in', public._est_tokens(length(p_prompt)),
    'warning', public._cfg('prompt_warning') #>> '{}');
end $$;

create or replace function public.complete_job(
  p_node_key text, p_job_id uuid, p_output text,
  p_node_tokens_in integer default null, p_node_tokens_out integer default null
) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare n public.nodes := public._node(p_node_key);
        j public.jobs;
        v_out_text text; v_in integer; v_out integer;
        v_receipt text; v_sig text; v_strike boolean := false; v_hidden boolean := false;
begin
  select * into j from public.jobs where id = p_job_id for update;
  if not found or j.node_id <> n.id then
    raise exception 'job_not_found' using hint = 'No such job for this node.';
  end if;
  if j.status <> 'running' then
    raise exception 'job_not_running' using hint = 'Job is ' || j.status || '.';
  end if;

  v_out_text := left(coalesce(p_output, ''), j.max_output_tokens * 4);
  v_in  := public._est_tokens(j.prompt_chars);
  v_out := public._est_tokens(length(v_out_text));

  if (p_node_tokens_in  is not null and abs(p_node_tokens_in  - v_in)  > 0.25 * greatest(v_in, 1))
  or (p_node_tokens_out is not null and abs(p_node_tokens_out - v_out) > 0.25 * greatest(v_out, 1)) then
    v_strike := true;
  end if;

  v_receipt := jsonb_build_object(
    'v', 2, 'job_id', j.id, 'node_id', j.node_id, 'offer_id', j.offer_id, 'model', j.model,
    'market', j.market, 'prompt_sha256', j.prompt_sha256,
    'est_tokens_in', v_in, 'est_tokens_out', v_out,
    'node_tokens_in', p_node_tokens_in, 'node_tokens_out', p_node_tokens_out,
    'finished_at', now())::text;
  v_sig := encode(extensions.hmac(v_receipt, public._cfg('hmac_secret') #>> '{}', 'sha256'), 'hex');

  update public.jobs
     set status = 'done', output = v_out_text, prompt = null,
         est_tokens_in = v_in, est_tokens_out = v_out,
         node_tokens_in = p_node_tokens_in, node_tokens_out = p_node_tokens_out,
         receipt = v_receipt, receipt_sig = v_sig, finished_at = now()
   where id = j.id;
  update public.nodes
     set jobs_done = jobs_done + 1, last_seen = now(),
         strikes = strikes + case when v_strike then 1 else 0 end
   where id = n.id;
  if v_strike then v_hidden := public._maybe_hide(n.id); end if;

  return jsonb_build_object('job_id', j.id, 'status', 'done', 'strike', v_strike, 'node_hidden', v_hidden,
    'est_tokens_in', v_in, 'est_tokens_out', v_out);
end $$;

create or replace function public.fail_job(p_node_key text, p_job_id uuid, p_reason text default null) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare n public.nodes := public._node(p_node_key);
        j public.jobs;
begin
  select * into j from public.jobs where id = p_job_id;
  if not found or j.node_id <> n.id then
    raise exception 'job_not_found' using hint = 'No such job for this node.';
  end if;
  if j.status not in ('queued','running') then
    raise exception 'job_not_running' using hint = 'Job is ' || j.status || '.';
  end if;
  perform public._refund(j.id, 'failed', left(coalesce(p_reason, 'node reported failure'), 200));
  return jsonb_build_object('job_id', j.id, 'status', 'failed');
end $$;

create or replace function public.get_job(p_api_key text, p_job_id uuid) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare a public.accounts := public._account(p_api_key);
        j public.jobs; n public.nodes;
begin
  perform public.expire_stale();
  select * into j from public.jobs where id = p_job_id and buyer_id = a.id;
  if not found then raise exception 'job_not_found' using hint = 'No such job on this account.'; end if;
  select * into n from public.nodes where id = j.node_id;
  return jsonb_build_object(
    'job_id', j.id, 'status', j.status, 'model', j.model, 'market', j.market,
    'node_name', n.name, 'hardware', n.hardware, 'region', n.region,
    'backend', n.backend, 'mock', n.backend = 'mock', 'house', n.house,
    'output', j.output, 'est_tokens_in', j.est_tokens_in, 'est_tokens_out', j.est_tokens_out,
    'seconds', case when j.claimed_at is not null and j.finished_at is not null
                    then round(extract(epoch from (j.finished_at - j.claimed_at))::numeric, 2) end,
    'fail_reason', j.fail_reason, 'reported', exists (select 1 from public.job_reports r where r.job_id = j.id),
    'receipt', j.receipt::jsonb, 'receipt_sig', j.receipt_sig,
    'created_at', j.created_at, 'finished_at', j.finished_at);
end $$;

create or replace function public.get_usage(p_api_key text) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare a public.accounts := public._account(p_api_key);
        v_day timestamptz := date_trunc('day', now() at time zone 'utc') at time zone 'utc';
        v_jobs integer; v_chars bigint;
begin
  perform public.expire_stale();
  select count(*), coalesce(sum(prompt_chars), 0) into v_jobs, v_chars
    from public.jobs where buyer_id = a.id and created_at >= v_day;
  return jsonb_build_object(
    'account_id', a.id, 'display_name', a.display_name,
    'jobs_today', v_jobs, 'chars_today', v_chars,
    'resets_at', v_day + interval '1 day',
    'limits', jsonb_build_object(
      'jobs_per_account_day', public._cfg_int('jobs_per_account_day'),
      'chars_per_account_day', public._cfg_int('chars_per_account_day'),
      'max_prompt_chars', public._cfg_int('max_prompt_chars'),
      'max_output_tokens', public._cfg_int('max_output_tokens')),
    'jobs', coalesce((select jsonb_agg(x order by x->>'created_at' desc) from (
        select jsonb_build_object('job_id', j.id, 'status', j.status, 'model', j.model,
          'est_tokens_in', j.est_tokens_in, 'est_tokens_out', j.est_tokens_out,
          'seconds', case when j.claimed_at is not null and j.finished_at is not null
                          then round(extract(epoch from (j.finished_at - j.claimed_at))::numeric, 2) end,
          'created_at', j.created_at) x
          from public.jobs j where j.buyer_id = a.id order by j.created_at desc limit 20) s), '[]'::jsonb),
    'served', jsonb_build_object(
      'jobs', (select count(*) from public.jobs where seller_id = a.id and status = 'done'),
      'tokens', (select coalesce(sum(coalesce(est_tokens_in,0) + coalesce(est_tokens_out,0)), 0)
                   from public.jobs where seller_id = a.id and status = 'done'),
      'recent', coalesce((select jsonb_agg(x order by x->>'created_at' desc) from (
          select jsonb_build_object('job_id', j.id, 'status', j.status, 'model', j.model,
            'est_tokens_in', j.est_tokens_in, 'est_tokens_out', j.est_tokens_out, 'created_at', j.created_at) x
            from public.jobs j where j.seller_id = a.id order by j.created_at desc limit 20) s), '[]'::jsonb)),
    'nodes', coalesce((select jsonb_agg(jsonb_build_object('node_id', n.id, 'name', n.name,
          'hardware', n.hardware, 'backend', n.backend, 'status', n.status,
          'online', public._is_online(n), 'last_seen', n.last_seen,
          'sandbox_verified', n.sandbox_verified, 'measured_tps', n.measured_tps,
          'jobs_done', n.jobs_done, 'strikes', n.strikes,
          'tokens_served', (select coalesce(sum(coalesce(est_tokens_in,0) + coalesce(est_tokens_out,0)), 0)
                              from public.jobs where node_id = n.id and status = 'done'),
          'reports', (select count(*) from public.job_reports r where r.node_id = n.id),
          'hidden', n.hidden, 'hidden_reason', n.hidden_reason) order by n.created_at)
          from public.nodes n where n.account_id = a.id), '[]'::jsonb));
end $$;

create or replace function public.report_job(p_api_key text, p_job_id uuid, p_reason text) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare a public.accounts := public._account(p_api_key);
        j public.jobs; v_reason text := lower(btrim(coalesce(p_reason, ''))); v_hidden boolean;
begin
  if v_reason not in ('harmful','wrong_model','spam','other') then
    raise exception 'invalid_reason' using hint = 'Reason must be harmful, wrong_model, spam or other.';
  end if;
  select * into j from public.jobs where id = p_job_id and buyer_id = a.id;
  if not found then raise exception 'job_not_found' using hint = 'You can only report jobs you ran.'; end if;
  if j.status <> 'done' then raise exception 'job_not_done' using hint = 'Only finished jobs can be reported.'; end if;
  if exists (select 1 from public.job_reports where job_id = j.id) then
    raise exception 'already_reported' using hint = 'This job was already reported.';
  end if;
  insert into public.job_reports(job_id, node_id, reporter_id, reason) values (j.id, j.node_id, a.id, v_reason);
  v_hidden := public._maybe_hide(j.node_id);
  return jsonb_build_object('job_id', j.id, 'reported', true, 'reason', v_reason,
    'note', 'Thanks. Nodes with repeated reports are hidden until the owner reviews them.');
end $$;

create or replace function public.contributors() returns jsonb
language sql stable security definer set search_path = public as $$
  select coalesce(jsonb_agg(x.j order by x.jobs desc, x.tokens desc), '[]'::jsonb)
    from (select jsonb_build_object(
                   'node_name', n.name, 'hardware', n.hardware, 'region', n.region,
                   'backend', n.backend, 'mock', n.backend = 'mock', 'house', n.house,
                   'jobs_served', n.jobs_done, 'tokens_served', t.tokens,
                   'online', public._is_online(n) and not n.hidden) j,
                 n.jobs_done jobs, t.tokens
            from public.nodes n
            cross join lateral (select coalesce(sum(coalesce(est_tokens_in,0) + coalesce(est_tokens_out,0)), 0) tokens
                                  from public.jobs where node_id = n.id and status = 'done') t
           where n.jobs_done > 0 and not n.hidden
           order by n.jobs_done desc, t.tokens desc
           limit 50) x
$$;

-- ---------------------------------------------------------------- owner monitoring (no client access)

create or replace view public.security_overview with (security_invoker = true) as
with days as (
  select generate_series(date_trunc('day', now() at time zone 'utc') - interval '29 days',
                         date_trunc('day', now() at time zone 'utc'), interval '1 day')::date as day
)
select
  d.day,
  (select count(*) from public.accounts x where (x.created_at at time zone 'utc')::date = d.day) as new_accounts,
  (select count(*) from public.jobs j where (j.created_at at time zone 'utc')::date = d.day) as jobs,
  (select coalesce(sum(j.prompt_chars), 0) from public.jobs j where (j.created_at at time zone 'utc')::date = d.day) as prompt_chars,
  (select coalesce(jsonb_agg(t order by t.jobs desc), '[]'::jsonb) from (
      select j.buyer_id as account_id, count(*) as jobs, sum(j.prompt_chars) as chars
        from public.jobs j where (j.created_at at time zone 'utc')::date = d.day
       group by j.buyer_id order by count(*) desc limit 10) t) as top_accounts,
  (select coalesce(jsonb_agg(t), '[]'::jsonb) from (
      select j.buyer_id as account_id, count(*) as jobs, sum(j.prompt_chars) as chars
        from public.jobs j where (j.created_at at time zone 'utc')::date = d.day
       group by j.buyer_id
      having count(*) >= public._cfg_int('jobs_per_account_day')
          or sum(j.prompt_chars) >= public._cfg_int('chars_per_account_day') * 0.95) t) as accounts_at_limit,
  (select count(*) from (
      select s.ip_hash from public.account_signups s
       where s.ip_hash is not null and (s.created_at at time zone 'utc')::date = d.day
       group by s.ip_hash, date_trunc('hour', s.created_at)
      having count(*) >= public._cfg_int('accounts_per_ip_hour')) t) as addresses_at_signup_limit,
  (select count(*) from public.job_reports r where (r.created_at at time zone 'utc')::date = d.day) as reports,
  (select coalesce(jsonb_agg(t), '[]'::jsonb) from (
      select n.id as node_id, n.name, n.account_id, n.strikes,
             (select count(*) from public.job_reports r where r.node_id = n.id) as reports, n.hidden
        from public.nodes n
       where n.strikes > 0 or exists (select 1 from public.job_reports r where r.node_id = n.id)) t) as nodes_flagged_now,
  (select coalesce(jsonb_agg(jsonb_build_object('node_id', n.id, 'name', n.name, 'reason', n.hidden_reason,
                                                'hidden_at', n.hidden_at)), '[]'::jsonb)
     from public.nodes n where n.hidden) as hidden_nodes_now
from days d
order by d.day desc;

revoke all on public.security_overview from public, anon, authenticated;

-- ---------------------------------------------------------------- privileges

revoke all on all functions in schema public from public, anon, authenticated;
grant usage on schema public to anon, authenticated;
grant execute on function
  public.create_account(text),
  public.register_node(text, text, text, text, text, text, boolean, double precision),
  public.set_offer(text, text, text),
  public.heartbeat(text, text),
  public.list_offers(text, text),
  public.market_stats(),
  public.run_job(text, text, text, uuid, integer),
  public.claim_job(text),
  public.complete_job(text, uuid, text, integer, integer),
  public.fail_job(text, uuid, text),
  public.get_job(text, uuid),
  public.get_usage(text),
  public.report_job(text, uuid, text),
  public.contributors(),
  public.oauth_register(jsonb, text),
  public.oauth_check_client(text, text),
  public.oauth_approve(text, text, text, text),
  public.oauth_exchange(text, text, text, text),
  public.oauth_refresh(text, text)
to anon, authenticated;

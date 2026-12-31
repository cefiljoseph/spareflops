-- SpareFlops v1 coordinator: tables + RPC functions.
-- Apply once to a fresh Supabase project (Postgres 17). Also runs on plain Postgres 16+
-- for local tests (the test harness creates the anon/authenticated roles first).
--
-- Security model:
--   * Every table has RLS enabled and NO policies, and table privileges are revoked
--     from anon/authenticated. Clients cannot read or write tables directly.
--   * Clients only call the SECURITY DEFINER functions below, granted to anon.
--     Each one authenticates with a secret key that is stored only as a SHA-256 hash.
--   * pgcrypto lives in the "extensions" schema (Supabase convention); functions
--     call it schema-qualified so search_path can stay pinned to public.

create schema if not exists extensions;
create extension if not exists pgcrypto with schema extensions;

-- ---------------------------------------------------------------- tables

create table if not exists public.app_config (
  key   text primary key,
  value jsonb not null
);

create table if not exists public.accounts (
  id              uuid primary key default gen_random_uuid(),
  display_name    text not null,
  key_hash        bytea not null unique,
  balance_micro   bigint not null default 0 check (balance_micro >= 0),
  held_micro      bigint not null default 0 check (held_micro >= 0),
  pending_micro   bigint not null default 0 check (pending_micro >= 0),
  test_grant_given boolean not null default false,
  kyc_status      text not null default 'none' check (kyc_status in ('none','pending','verified','rejected')),
  created_at      timestamptz not null default now()
);

create table if not exists public.nodes (
  id               uuid primary key default gen_random_uuid(),
  account_id       uuid not null references public.accounts(id),
  key_hash         bytea not null unique,
  name             text not null,
  hardware         text not null,
  region           text not null,
  os               text not null,
  backend          text not null check (backend in ('mock','ollama','llamacpp')),
  sandbox_verified boolean not null default false,
  measured_tps     double precision,
  house            boolean not null default false,   -- "Run by SpareFlops"; never settable by RPC
  status           text not null default 'offline' check (status in ('online','paused','offline')),
  last_seen        timestamptz,
  strikes          integer not null default 0,
  canary_pass      integer not null default 0,
  canary_total     integer not null default 0,
  jobs_done        integer not null default 0,
  created_at       timestamptz not null default now()
);

create table if not exists public.offers (
  id               uuid primary key default gen_random_uuid(),
  node_id          uuid not null references public.nodes(id),
  market           text not null check (market in ('gpu','ram')),
  model            text not null,
  price_in_micro   bigint,   -- per 1M estimated input tokens (gpu)
  price_out_micro  bigint,   -- per 1M estimated output tokens (gpu)
  price_hour_micro bigint,   -- per reserved hour (ram)
  active           boolean not null default true,
  created_at       timestamptz not null default now()
);
create unique index if not exists offers_one_active_per_market
  on public.offers(node_id, market) where active;

create table if not exists public.reservations (
  id          uuid primary key default gen_random_uuid(),
  buyer_id    uuid not null references public.accounts(id),
  offer_id    uuid not null references public.offers(id),
  node_id     uuid not null references public.nodes(id),
  hours       integer not null check (hours >= 1),
  cost_micro  bigint not null,
  starts_at   timestamptz not null default now(),
  ends_at     timestamptz not null
);

create table if not exists public.jobs (
  id                 uuid primary key default gen_random_uuid(),
  buyer_id           uuid not null references public.accounts(id),
  seller_id          uuid not null references public.accounts(id),
  node_id            uuid not null references public.nodes(id),
  offer_id           uuid not null references public.offers(id),
  reservation_id     uuid references public.reservations(id),
  market             text not null,
  model              text not null,
  prompt             text,              -- deleted (set null) at settlement, failure or expiry
  prompt_chars       integer not null,
  prompt_sha256      text not null,
  max_output_tokens  integer not null,
  max_cost_micro     bigint not null,
  hold_micro         bigint not null,
  status             text not null default 'queued'
                     check (status in ('queued','running','done','failed','expired')),
  output             text,
  est_tokens_in      integer,
  est_tokens_out     integer,
  node_tokens_in     integer,
  node_tokens_out    integer,
  cost_micro         bigint,
  seller_micro       bigint,
  fee_micro          bigint,
  receipt            text,              -- canonical JSON text that was signed
  receipt_sig        text,              -- hex HMAC-SHA256 of receipt with app_config.hmac_secret
  fail_reason        text,
  created_at         timestamptz not null default now(),
  claimed_at         timestamptz,
  finished_at        timestamptz
);
create index if not exists jobs_node_queue on public.jobs(node_id, status, created_at);

create table if not exists public.ledger (
  id              bigserial primary key,
  account_id      uuid references public.accounts(id),   -- null = platform
  job_id          uuid references public.jobs(id),
  reservation_id  uuid references public.reservations(id),
  kind            text not null check (kind in ('test_grant','buyer_debit','seller_credit','platform_fee')),
  amount_micro    bigint not null,
  clears_at       timestamptz,
  created_at      timestamptz not null default now()
);

alter table public.app_config   enable row level security;
alter table public.accounts     enable row level security;
alter table public.nodes        enable row level security;
alter table public.offers       enable row level security;
alter table public.reservations enable row level security;
alter table public.jobs         enable row level security;
alter table public.ledger       enable row level security;

revoke all on all tables    in schema public from anon, authenticated;
revoke all on all sequences in schema public from anon, authenticated;

-- ---------------------------------------------------------------- config

insert into public.app_config(key, value) values
  ('platform_fee_bps',              '1000'),
  ('min_charge_gpu_micro',          '1000'),
  ('ram_min_hours',                 '1'),
  ('ram_max_hours',                 '24'),
  ('gpu_price_min_micro',           '10000'),
  ('gpu_price_max_micro',           '20000000'),
  ('ram_price_min_micro',           '50000'),
  ('ram_price_max_micro',           '5000000'),
  ('holdback_days',                 '7'),
  ('test_grant_micro',              '5000000'),
  ('test_grant_global_cap_micro',   '5000000000'),
  ('test_earnings_payable',         'false'),
  ('self_trade_block',              'true'),
  ('default_job_spend_cap_micro',   '1000000'),
  ('daily_key_cap_micro',           '5000000'),
  ('real_money',                    'false'),
  ('online_window_seconds',         '90'),
  ('queued_timeout_seconds',        '120'),
  ('running_timeout_seconds',       '300'),
  ('max_prompt_chars',              '200000'),
  ('max_output_tokens',             '8192'),
  ('inr_rate',                      '85.5'),
  ('inr_rate_date',                 '"2026-12-31"'),
  ('gpu_models', '["llama-3.1-8b","qwen-2.5-14b","mistral-small-24b","deepseek-r1-32b","llama-3.3-70b"]'),
  ('ram_models', '["llama-3.3-70b","qwen-2.5-72b","deepseek-r1-70b"]'),
  ('prompt_warning', to_jsonb('Two parties can read this prompt: the seller''s machine that runs it, and SpareFlops'' server that passes it along. Prompts are deleted once the job is settled. Don''t send passwords, keys or private data.'::text))
on conflict (key) do nothing;

-- Generated in the database, never committed anywhere.
insert into public.app_config(key, value)
values ('hmac_secret', to_jsonb(encode(extensions.gen_random_bytes(32), 'hex')))
on conflict (key) do nothing;

-- ---------------------------------------------------------------- internal helpers

create or replace function public._cfg(p_key text) returns jsonb
language sql stable security definer set search_path = public as $$
  select value from public.app_config where key = p_key
$$;

create or replace function public._cfg_int(p_key text) returns bigint
language sql stable security definer set search_path = public as $$
  select (value #>> '{}')::bigint from public.app_config where key = p_key
$$;

create or replace function public._hash(p_key text) returns bytea
language sql immutable set search_path = public as $$
  select extensions.digest(coalesce(p_key, ''), 'sha256')
$$;

create or replace function public._new_key(p_prefix text) returns text
language sql volatile set search_path = public as $$
  select p_prefix || encode(extensions.gen_random_bytes(24), 'hex')
$$;

create or replace function public._account(p_api_key text) returns public.accounts
language plpgsql stable security definer set search_path = public as $$
declare a public.accounts;
begin
  if p_api_key is null or p_api_key not like 'sfb\_%' then
    raise exception 'invalid_key' using hint = 'Use an account key that starts with sfb_.';
  end if;
  select * into a from public.accounts where key_hash = public._hash(p_api_key);
  if not found then
    raise exception 'invalid_key' using hint = 'No account has this key.';
  end if;
  return a;
end $$;

create or replace function public._node(p_node_key text) returns public.nodes
language plpgsql stable security definer set search_path = public as $$
declare n public.nodes;
begin
  if p_node_key is null or p_node_key not like 'sfn\_%' then
    raise exception 'invalid_key' using hint = 'Use a node key that starts with sfn_.';
  end if;
  select * into n from public.nodes where key_hash = public._hash(p_node_key);
  if not found then
    raise exception 'invalid_key' using hint = 'No node has this key.';
  end if;
  return n;
end $$;

create or replace function public._is_online(n public.nodes) returns boolean
language sql stable security definer set search_path = public as $$
  select n.status = 'online'
     and n.last_seen is not null
     and n.last_seen > now() - make_interval(secs => public._cfg_int('online_window_seconds'))
$$;

create or replace function public._est_tokens(p_chars integer) returns integer
language sql immutable as $$ select ceil(greatest(coalesce(p_chars,0),0) / 4.0)::integer $$;

-- Refund a queued/running job's full hold and delete its prompt.
create or replace function public._refund(p_job_id uuid, p_status text, p_reason text) returns void
language plpgsql security definer set search_path = public as $$
declare j public.jobs;
begin
  select * into j from public.jobs where id = p_job_id for update;
  if not found or j.status not in ('queued','running') then return; end if;
  update public.accounts
     set balance_micro = balance_micro + j.hold_micro,
         held_micro    = held_micro - j.hold_micro
   where id = j.buyer_id;
  update public.jobs
     set status = p_status, fail_reason = p_reason, prompt = null, finished_at = now()
   where id = j.id;
end $$;

-- Queued > 120 s or running > 300 s: refund in full. Called from other RPCs.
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
    perform public._refund(r.id, 'expired', 'timed out; hold released in full');
    n := n + 1;
  end loop;
  return n;
end $$;

create or replace function public._offer_json(o public.offers, n public.nodes) returns jsonb
language sql stable security definer set search_path = public as $$
  select jsonb_build_object(
    'offer_id', o.id, 'market', o.market, 'model', o.model,
    'price_in_micro', o.price_in_micro, 'price_out_micro', o.price_out_micro,
    'price_hour_micro', o.price_hour_micro,
    'node_name', n.name, 'hardware', n.hardware, 'region', n.region, 'os', n.os,
    'backend', n.backend, 'mock', n.backend = 'mock',
    'measured_tps', n.measured_tps, 'sandbox_verified', n.sandbox_verified,
    'canary_pass', n.canary_pass, 'canary_total', n.canary_total,
    'jobs_done', n.jobs_done, 'house', n.house,
    'online', public._is_online(n), 'last_seen', n.last_seen)
$$;

-- ---------------------------------------------------------------- public RPCs

create or replace function public.create_account(p_display_name text) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare
  v_key text := public._new_key('sfb_');
  v_id uuid;
  v_grant bigint := public._cfg_int('test_grant_micro');
  v_given bigint;
  v_granted boolean := false;
begin
  if p_display_name is null or length(btrim(p_display_name)) = 0 or length(p_display_name) > 60 then
    raise exception 'invalid_name' using hint = 'Give a display name of 1 to 60 characters.';
  end if;
  insert into public.accounts(display_name, key_hash)
  values (btrim(p_display_name), public._hash(v_key)) returning id into v_id;

  -- One grant per account, while the global test-credit cap allows it.
  perform pg_advisory_xact_lock(hashtext('spareflops_test_grant'));
  select coalesce(sum(amount_micro), 0) into v_given from public.ledger where kind = 'test_grant';
  if v_given + v_grant <= public._cfg_int('test_grant_global_cap_micro') then
    update public.accounts
       set balance_micro = balance_micro + v_grant, test_grant_given = true
     where id = v_id and not test_grant_given;
    if found then
      insert into public.ledger(account_id, kind, amount_micro) values (v_id, 'test_grant', v_grant);
      v_granted := true;
    end if;
  end if;

  return jsonb_build_object(
    'account_id', v_id, 'api_key', v_key,
    'test_grant_micro', case when v_granted then v_grant else 0 end,
    'note', case when v_granted then 'Test credit only. It cannot be withdrawn and test earnings are never paid out.'
                 else 'The test-credit pool is used up, so this account starts at $0.' end);
end $$;

create or replace function public.register_node(
  p_api_key text, p_name text, p_hardware text, p_region text, p_os text,
  p_backend text, p_sandbox_verified boolean, p_measured_tps double precision
) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare a public.accounts := public._account(p_api_key);
        v_key text := public._new_key('sfn_');
        v_id uuid;
begin
  if p_backend not in ('mock','ollama','llamacpp') then
    raise exception 'invalid_backend' using hint = 'Backend must be mock, ollama or llamacpp.';
  end if;
  if p_measured_tps is null or p_measured_tps <= 0 then
    raise exception 'not_measured' using hint = 'Run `spareflops check` so the node has a measured speed.';
  end if;
  if coalesce(length(p_name),0) not between 1 and 60 or coalesce(length(p_hardware),0) not between 1 and 120
     or coalesce(length(p_region),0) not between 1 and 60 or coalesce(length(p_os),0) not between 1 and 40 then
    raise exception 'invalid_field' using hint = 'Name, hardware, region and OS must be short non-empty strings.';
  end if;
  insert into public.nodes(account_id, key_hash, name, hardware, region, os, backend,
                           sandbox_verified, measured_tps, status, last_seen)
  values (a.id, public._hash(v_key), p_name, p_hardware, p_region, p_os, p_backend,
          coalesce(p_sandbox_verified, false), p_measured_tps, 'offline', null)
  returning id into v_id;
  return jsonb_build_object('node_id', v_id, 'node_key', v_key);
end $$;

create or replace function public.set_offer(
  p_node_key text, p_market text, p_model text,
  p_price_in_micro bigint default null, p_price_out_micro bigint default null,
  p_price_hour_micro bigint default null
) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare n public.nodes := public._node(p_node_key);
        v_id uuid;
begin
  if p_market = 'gpu' then
    if not (public._cfg('gpu_models') ? p_model) then
      raise exception 'model_not_allowed' using hint = 'GPU models: ' || (public._cfg('gpu_models'))::text;
    end if;
    if p_price_in_micro is null or p_price_out_micro is null
       or p_price_in_micro  not between public._cfg_int('gpu_price_min_micro') and public._cfg_int('gpu_price_max_micro')
       or p_price_out_micro not between public._cfg_int('gpu_price_min_micro') and public._cfg_int('gpu_price_max_micro') then
      raise exception 'price_out_of_band' using hint = 'GPU prices must be $0.01 to $20.00 per 1M tokens.';
    end if;
    p_price_hour_micro := null;
  elsif p_market = 'ram' then
    if not (public._cfg('ram_models') ? p_model) then
      raise exception 'model_not_allowed' using hint = 'RAM models: ' || (public._cfg('ram_models'))::text;
    end if;
    if p_price_hour_micro is null
       or p_price_hour_micro not between public._cfg_int('ram_price_min_micro') and public._cfg_int('ram_price_max_micro') then
      raise exception 'price_out_of_band' using hint = 'RAM prices must be $0.05 to $5.00 per hour.';
    end if;
    p_price_in_micro := null; p_price_out_micro := null;
  else
    raise exception 'invalid_market' using hint = 'Market must be gpu or ram.';
  end if;

  update public.offers set active = false where node_id = n.id and market = p_market and active;
  insert into public.offers(node_id, market, model, price_in_micro, price_out_micro, price_hour_micro)
  values (n.id, p_market, p_model, p_price_in_micro, p_price_out_micro, p_price_hour_micro)
  returning id into v_id;
  return jsonb_build_object('offer_id', v_id, 'market', p_market, 'model', p_model,
    'price_in_micro', p_price_in_micro, 'price_out_micro', p_price_out_micro,
    'price_hour_micro', p_price_hour_micro,
    'seller_share_bps', 10000 - public._cfg_int('platform_fee_bps'));
end $$;

create or replace function public.heartbeat(p_node_key text, p_status text default 'online') returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare n public.nodes := public._node(p_node_key);
begin
  if p_status not in ('online','paused') then
    raise exception 'invalid_status' using hint = 'Status must be online or paused.';
  end if;
  update public.nodes set status = p_status, last_seen = now() where id = n.id;
  return jsonb_build_object('node_id', n.id, 'status', p_status, 'last_seen', now(),
    'queued_jobs', (select count(*) from public.jobs where node_id = n.id and status = 'queued'));
end $$;

create or replace function public.list_offers(p_market text default 'gpu', p_model text default null) returns jsonb
language sql stable security definer set search_path = public as $$
  select coalesce(jsonb_agg(public._offer_json(o, n)
           order by coalesce(o.price_out_micro, o.price_hour_micro), o.price_in_micro nulls last, n.measured_tps desc), '[]'::jsonb)
    from public.offers o join public.nodes n on n.id = o.node_id
   where o.active and o.market = coalesce(p_market, 'gpu')
     and (p_model is null or o.model = p_model)
     and public._is_online(n)
$$;

create or replace function public.market_stats() returns jsonb
language sql stable security definer set search_path = public as $$
  select jsonb_build_object(
    'gpu_offers_online', (select count(*) from public.offers o join public.nodes n on n.id=o.node_id
                           where o.active and o.market='gpu' and public._is_online(n)),
    'ram_offers_online', (select count(*) from public.offers o join public.nodes n on n.id=o.node_id
                           where o.active and o.market='ram' and public._is_online(n)),
    'nodes_online',      (select count(*) from public.nodes n where public._is_online(n)),
    'cheapest_gpu_out_micro', (select min(o.price_out_micro) from public.offers o join public.nodes n on n.id=o.node_id
                           where o.active and o.market='gpu' and public._is_online(n)),
    'cheapest_ram_hour_micro', (select min(o.price_hour_micro) from public.offers o join public.nodes n on n.id=o.node_id
                           where o.active and o.market='ram' and public._is_online(n)),
    'jobs_done', (select count(*) from public.jobs where status = 'done'),
    'inr_rate', public._cfg('inr_rate'), 'inr_rate_date', public._cfg('inr_rate_date'),
    'real_money', public._cfg('real_money'),
    'updated_at', now())
$$;

create or replace function public.quote_job(
  p_api_key text, p_model text default null, p_offer_id uuid default null,
  p_prompt_chars integer default 0, p_max_output_tokens integer default 512
) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare a public.accounts := public._account(p_api_key);
        o public.offers; n public.nodes;
        v_in integer; v_worst bigint; v_min bigint := public._cfg_int('min_charge_gpu_micro');
        v_res public.reservations;
begin
  perform public.expire_stale();
  if p_max_output_tokens is null or p_max_output_tokens < 1 or p_max_output_tokens > public._cfg_int('max_output_tokens') then
    raise exception 'invalid_max_output_tokens' using hint = 'Use 1 to 8192 output tokens.';
  end if;
  if p_offer_id is not null then
    select o2.* into o from public.offers o2 where o2.id = p_offer_id and o2.active;
    if not found then raise exception 'offer_not_found' using hint = 'That offer is not active.'; end if;
    select * into n from public.nodes where id = o.node_id;
    if n.account_id = a.id and (public._cfg('self_trade_block'))::boolean then
      raise exception 'self_trade_blocked' using hint = 'You cannot buy from your own node.';
    end if;
    if not public._is_online(n) then raise exception 'offer_offline' using hint = 'That node is not online.'; end if;
  else
    if p_model is null then raise exception 'model_required' using hint = 'Give a model or an offer_id.'; end if;
    select o2.* into o
      from public.offers o2 join public.nodes n2 on n2.id = o2.node_id
     where o2.active and o2.market = 'gpu' and o2.model = p_model and public._is_online(n2)
       and n2.account_id <> a.id
     order by o2.price_out_micro, o2.price_in_micro, n2.measured_tps desc
     limit 1;
    if not found then
      raise exception 'no_offer_online' using hint = 'No other seller is online for ' || p_model || ' right now.';
    end if;
    select * into n from public.nodes where id = o.node_id;
  end if;

  v_in := public._est_tokens(p_prompt_chars);
  if o.market = 'ram' then
    select * into v_res from public.reservations
     where buyer_id = a.id and offer_id = o.id and now() between starts_at and ends_at
     order by ends_at desc limit 1;
    return jsonb_build_object('offer', public._offer_json(o, n), 'market', 'ram',
      'reservation_active', v_res.id is not null, 'reservation_ends_at', v_res.ends_at,
      'est_max_cost_micro', 0, 'min_charge_micro', 0,
      'note', case when v_res.id is null
                   then 'RAM beta: reserve hours first with reserve_ram; jobs inside the reservation cost nothing extra.'
                   else 'Covered by your reservation.' end,
      'warning', public._cfg('prompt_warning') #>> '{}');
  end if;

  v_worst := ceil((v_in::numeric * o.price_in_micro + p_max_output_tokens::numeric * o.price_out_micro) / 1000000);
  return jsonb_build_object(
    'offer', public._offer_json(o, n), 'market', 'gpu',
    'est_tokens_in', v_in, 'max_output_tokens', p_max_output_tokens,
    'est_max_cost_micro', greatest(v_worst, v_min),
    'min_charge_micro', v_min,
    'balance_micro', a.balance_micro,
    'inr_rate', public._cfg('inr_rate'), 'inr_rate_date', public._cfg('inr_rate_date'),
    'tokens_note', 'Tokens are estimated as characters / 4.',
    'warning', public._cfg('prompt_warning') #>> '{}');
end $$;

create or replace function public.run_job(
  p_api_key text, p_offer_id uuid, p_prompt text, p_max_cost_micro bigint,
  p_max_output_tokens integer default 512
) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare a public.accounts := public._account(p_api_key);
        o public.offers; n public.nodes; v_res public.reservations;
        v_min bigint := public._cfg_int('min_charge_gpu_micro');
        v_in integer; v_out integer; v_hold bigint; v_afford bigint; v_today bigint; v_id uuid;
begin
  perform public.expire_stale();
  if p_prompt is null or length(p_prompt) = 0 then
    raise exception 'empty_prompt' using hint = 'Send a non-empty prompt.';
  end if;
  if length(p_prompt) > public._cfg_int('max_prompt_chars') then
    raise exception 'prompt_too_long' using hint = 'Prompts are limited to 200,000 characters.';
  end if;
  if p_max_output_tokens is null or p_max_output_tokens < 1 or p_max_output_tokens > public._cfg_int('max_output_tokens') then
    raise exception 'invalid_max_output_tokens' using hint = 'Use 1 to 8192 output tokens.';
  end if;
  select o2.* into o from public.offers o2 where o2.id = p_offer_id and o2.active;
  if not found then raise exception 'offer_not_found' using hint = 'Quote again; that offer is not active.'; end if;
  select * into n from public.nodes where id = o.node_id;
  if n.account_id = a.id and (public._cfg('self_trade_block'))::boolean then
    raise exception 'self_trade_blocked' using hint = 'You cannot buy from your own node.';
  end if;
  if not public._is_online(n) then raise exception 'offer_offline' using hint = 'That node went offline. Quote again.'; end if;

  v_in := public._est_tokens(length(p_prompt));
  v_out := p_max_output_tokens;

  if o.market = 'ram' then
    select * into v_res from public.reservations
     where buyer_id = a.id and offer_id = o.id and now() between starts_at and ends_at
     order by ends_at desc limit 1;
    if not found then raise exception 'reserve_first' using hint = 'Reserve RAM hours with reserve_ram first.'; end if;
    v_hold := 0;
  else
    if p_max_cost_micro is null or p_max_cost_micro < v_min then
      raise exception 'cap_below_minimum' using hint = 'The spend cap must be at least the $0.001 minimum charge.';
    end if;
    if p_max_cost_micro > public._cfg_int('default_job_spend_cap_micro') then
      raise exception 'cap_above_limit' using hint = 'A single job can spend at most $1.00 during the test phase.';
    end if;
    -- Shrink the output budget so the cap can never be exceeded.
    v_afford := floor((p_max_cost_micro::numeric * 1000000 - v_in::numeric * o.price_in_micro) / o.price_out_micro);
    if v_afford < 1 then
      raise exception 'cap_too_low' using hint = 'The cap does not cover the prompt. Quote again and raise the cap.';
    end if;
    v_out := least(v_out, v_afford)::integer;
    v_hold := p_max_cost_micro;

    select coalesce(sum(case when status in ('queued','running') then hold_micro else coalesce(cost_micro,0) end), 0)
      into v_today from public.jobs where buyer_id = a.id and created_at >= date_trunc('day', now());
    if v_today + v_hold > public._cfg_int('daily_key_cap_micro') then
      raise exception 'daily_cap_reached' using hint = 'This key has reached its $5.00 daily limit.';
    end if;

    update public.accounts
       set balance_micro = balance_micro - v_hold, held_micro = held_micro + v_hold
     where id = a.id and balance_micro >= v_hold;
    if not found then
      raise exception 'insufficient_balance' using hint = 'Balance is too low for this spend cap.';
    end if;
  end if;

  insert into public.jobs(buyer_id, seller_id, node_id, offer_id, reservation_id, market, model,
                          prompt, prompt_chars, prompt_sha256, max_output_tokens, max_cost_micro, hold_micro)
  values (a.id, n.account_id, n.id, o.id, v_res.id, o.market, o.model,
          p_prompt, length(p_prompt), encode(extensions.digest(p_prompt, 'sha256'), 'hex'),
          v_out, coalesce(p_max_cost_micro, 0), v_hold)
  returning id into v_id;

  return jsonb_build_object('job_id', v_id, 'status', 'queued', 'offer_id', o.id, 'model', o.model,
    'hold_micro', v_hold, 'max_output_tokens', v_out, 'est_tokens_in', v_in);
end $$;

create or replace function public.claim_job(p_node_key text) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare n public.nodes := public._node(p_node_key);
        j public.jobs;
begin
  perform public.expire_stale();
  update public.nodes set last_seen = now() where id = n.id;
  select * into j from public.jobs
   where node_id = n.id and status = 'queued'
   order by created_at limit 1
   for update skip locked;
  if not found then return jsonb_build_object('job', null); end if;
  update public.jobs set status = 'running', claimed_at = now() where id = j.id;
  return jsonb_build_object('job', jsonb_build_object(
    'job_id', j.id, 'model', j.model, 'market', j.market,
    'prompt', j.prompt, 'max_output_tokens', j.max_output_tokens));
end $$;

create or replace function public.complete_job(
  p_node_key text, p_job_id uuid, p_output text,
  p_node_tokens_in integer default null, p_node_tokens_out integer default null
) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare n public.nodes := public._node(p_node_key);
        j public.jobs; o public.offers;
        v_out_text text; v_in integer; v_out integer;
        v_cost bigint; v_seller bigint; v_fee bigint;
        v_receipt text; v_sig text; v_strike boolean := false;
        v_clears timestamptz := now() + make_interval(days => public._cfg_int('holdback_days')::integer);
begin
  select * into j from public.jobs where id = p_job_id for update;
  if not found or j.node_id <> n.id then
    raise exception 'job_not_found' using hint = 'No such job for this node.';
  end if;
  if j.status <> 'running' then
    raise exception 'job_not_running' using hint = 'Job is ' || j.status || '.';
  end if;
  select * into o from public.offers where id = j.offer_id;

  -- Coordinator's own count bills. Output beyond the job's budget is cut off.
  v_out_text := left(coalesce(p_output, ''), j.max_output_tokens * 4);
  v_in  := public._est_tokens(j.prompt_chars);
  v_out := public._est_tokens(length(v_out_text));

  if j.market = 'ram' then
    v_cost := 0;
  else
    v_cost := greatest(public._cfg_int('min_charge_gpu_micro'),
                       ceil((v_in::numeric * o.price_in_micro + v_out::numeric * o.price_out_micro) / 1000000)::bigint);
    v_cost := least(v_cost, j.hold_micro);   -- defensive; run_job already guarantees this
  end if;
  v_seller := floor(v_cost::numeric * (10000 - public._cfg_int('platform_fee_bps')) / 10000)::bigint;
  v_fee    := v_cost - v_seller;

  -- Self-reported counts are only a fraud signal: > 25 % off is a strike.
  if (p_node_tokens_in  is not null and abs(p_node_tokens_in  - v_in)  > 0.25 * greatest(v_in, 1))
  or (p_node_tokens_out is not null and abs(p_node_tokens_out - v_out) > 0.25 * greatest(v_out, 1)) then
    v_strike := true;
  end if;

  update public.accounts
     set held_micro = held_micro - j.hold_micro,
         balance_micro = balance_micro + (j.hold_micro - v_cost)
   where id = j.buyer_id;
  update public.accounts set pending_micro = pending_micro + v_seller where id = j.seller_id;

  if v_cost > 0 then
    insert into public.ledger(account_id, job_id, kind, amount_micro, clears_at) values
      (j.buyer_id,  j.id, 'buyer_debit',   -v_cost,  null),
      (j.seller_id, j.id, 'seller_credit',  v_seller, v_clears),
      (null,        j.id, 'platform_fee',   v_fee,    null);
  end if;

  v_receipt := jsonb_build_object(
    'v', 1, 'job_id', j.id, 'node_id', j.node_id, 'offer_id', j.offer_id, 'model', j.model,
    'market', j.market, 'prompt_sha256', j.prompt_sha256,
    'est_tokens_in', v_in, 'est_tokens_out', v_out,
    'node_tokens_in', p_node_tokens_in, 'node_tokens_out', p_node_tokens_out,
    'cost_micro', v_cost, 'seller_micro', v_seller, 'fee_micro', v_fee,
    'settled_at', now())::text;
  v_sig := encode(extensions.hmac(v_receipt, public._cfg('hmac_secret') #>> '{}', 'sha256'), 'hex');

  update public.jobs
     set status = 'done', output = v_out_text, prompt = null,
         est_tokens_in = v_in, est_tokens_out = v_out,
         node_tokens_in = p_node_tokens_in, node_tokens_out = p_node_tokens_out,
         cost_micro = v_cost, seller_micro = v_seller, fee_micro = v_fee,
         receipt = v_receipt, receipt_sig = v_sig, finished_at = now()
   where id = j.id;
  update public.nodes
     set jobs_done = jobs_done + 1, last_seen = now(),
         strikes = strikes + case when v_strike then 1 else 0 end
   where id = n.id;

  return jsonb_build_object('job_id', j.id, 'status', 'done', 'cost_micro', v_cost,
    'seller_micro', v_seller, 'fee_micro', v_fee, 'strike', v_strike,
    'earnings_clear_at', v_clears, 'earnings_payable', public._cfg('test_earnings_payable'));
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
  return jsonb_build_object('job_id', j.id, 'status', 'failed', 'refunded_micro', j.hold_micro);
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
    'max_cost_micro', j.max_cost_micro, 'cost_micro', j.cost_micro,
    'refunded_micro', case when j.status in ('failed','expired') then j.hold_micro else null end,
    'fail_reason', j.fail_reason, 'receipt', j.receipt::jsonb, 'receipt_sig', j.receipt_sig,
    'created_at', j.created_at, 'finished_at', j.finished_at);
end $$;

create or replace function public.reserve_ram(p_api_key text, p_offer_id uuid, p_hours integer) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare a public.accounts := public._account(p_api_key);
        o public.offers; n public.nodes;
        v_cost bigint; v_seller bigint; v_fee bigint; v_id uuid; v_ends timestamptz;
begin
  select o2.* into o from public.offers o2 where o2.id = p_offer_id and o2.active and o2.market = 'ram';
  if not found then raise exception 'offer_not_found' using hint = 'That RAM offer is not active.'; end if;
  select * into n from public.nodes where id = o.node_id;
  if n.account_id = a.id and (public._cfg('self_trade_block'))::boolean then
    raise exception 'self_trade_blocked' using hint = 'You cannot buy from your own node.';
  end if;
  if not public._is_online(n) then raise exception 'offer_offline' using hint = 'That node is not online.'; end if;
  if p_hours is null or p_hours < public._cfg_int('ram_min_hours') or p_hours > public._cfg_int('ram_max_hours') then
    raise exception 'invalid_hours' using hint = 'Reserve 1 to 24 whole hours.';
  end if;
  if exists (select 1 from public.reservations where node_id = n.id and ends_at > now()) then
    raise exception 'node_reserved' using hint = 'That machine is already reserved.';
  end if;
  v_cost := p_hours::bigint * o.price_hour_micro;
  if v_cost > public._cfg_int('daily_key_cap_micro') then
    raise exception 'daily_cap_reached' using hint = 'Reservations are limited to $5.00 per day during the test phase.';
  end if;
  update public.accounts set balance_micro = balance_micro - v_cost where id = a.id and balance_micro >= v_cost;
  if not found then raise exception 'insufficient_balance' using hint = 'Balance is too low for these hours.'; end if;
  v_seller := floor(v_cost::numeric * (10000 - public._cfg_int('platform_fee_bps')) / 10000)::bigint;
  v_fee := v_cost - v_seller;
  v_ends := now() + make_interval(hours => p_hours);
  insert into public.reservations(buyer_id, offer_id, node_id, hours, cost_micro, ends_at)
  values (a.id, o.id, n.id, p_hours, v_cost, v_ends) returning id into v_id;
  update public.accounts set pending_micro = pending_micro + v_seller where id = n.account_id;
  insert into public.ledger(account_id, reservation_id, kind, amount_micro, clears_at) values
    (a.id,         v_id, 'buyer_debit',   -v_cost,  null),
    (n.account_id, v_id, 'seller_credit',  v_seller, now() + make_interval(days => public._cfg_int('holdback_days')::integer)),
    (null,         v_id, 'platform_fee',   v_fee,    null);
  return jsonb_build_object('reservation_id', v_id, 'offer_id', o.id, 'hours', p_hours,
    'cost_micro', v_cost, 'ends_at', v_ends, 'model', o.model, 'hardware', n.hardware);
end $$;

create or replace function public.get_wallet(p_api_key text) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare a public.accounts := public._account(p_api_key);
begin
  perform public.expire_stale();
  select * into a from public.accounts where id = a.id;
  return jsonb_build_object(
    'account_id', a.id, 'display_name', a.display_name,
    'balance_micro', a.balance_micro, 'held_micro', a.held_micro,
    'pending_earnings_micro', a.pending_micro,
    'test_credit', not (public._cfg('real_money'))::boolean,
    'earnings_payable', public._cfg('test_earnings_payable'),
    'holdback_days', public._cfg('holdback_days'),
    'kyc_status', a.kyc_status,
    'inr_rate', public._cfg('inr_rate'), 'inr_rate_date', public._cfg('inr_rate_date'),
    'jobs', coalesce((select jsonb_agg(x order by x->>'created_at' desc) from (
        select jsonb_build_object('job_id', j.id, 'status', j.status, 'model', j.model,
          'cost_micro', j.cost_micro, 'est_tokens_in', j.est_tokens_in, 'est_tokens_out', j.est_tokens_out,
          'created_at', j.created_at) x
          from public.jobs j where j.buyer_id = a.id order by j.created_at desc limit 20) s), '[]'::jsonb),
    'served', coalesce((select jsonb_agg(x order by x->>'created_at' desc) from (
        select jsonb_build_object('job_id', j.id, 'status', j.status, 'model', j.model,
          'est_tokens_in', j.est_tokens_in, 'est_tokens_out', j.est_tokens_out,
          'gross_micro', j.cost_micro, 'fee_micro', j.fee_micro, 'net_micro', j.seller_micro,
          'created_at', j.created_at) x
          from public.jobs j where j.seller_id = a.id order by j.created_at desc limit 20) s), '[]'::jsonb),
    'nodes', coalesce((select jsonb_agg(jsonb_build_object('node_id', n.id, 'name', n.name,
          'hardware', n.hardware, 'backend', n.backend, 'status', n.status,
          'online', public._is_online(n), 'last_seen', n.last_seen,
          'sandbox_verified', n.sandbox_verified, 'measured_tps', n.measured_tps,
          'jobs_done', n.jobs_done, 'strikes', n.strikes) order by n.created_at)
          from public.nodes n where n.account_id = a.id), '[]'::jsonb));
end $$;

-- ---------------------------------------------------------------- privileges

revoke all on all functions in schema public from public, anon, authenticated;

grant usage on schema public to anon, authenticated;
grant execute on function
  public.create_account(text),
  public.get_wallet(text),
  public.register_node(text, text, text, text, text, text, boolean, double precision),
  public.set_offer(text, text, text, bigint, bigint, bigint),
  public.heartbeat(text, text),
  public.list_offers(text, text),
  public.market_stats(),
  public.quote_job(text, text, uuid, integer, integer),
  public.run_job(text, uuid, text, bigint, integer),
  public.claim_job(text),
  public.complete_job(text, uuid, text, integer, integer),
  public.fail_job(text, uuid, text),
  public.get_job(text, uuid),
  public.reserve_ram(text, uuid, integer),
  public.expire_stale()
to anon, authenticated;

-- Functions created later by this role must not be executable by default.
alter default privileges in schema public revoke execute on functions from public, anon, authenticated;

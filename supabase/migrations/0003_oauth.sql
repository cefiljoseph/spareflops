-- OAuth 2.1 for the remote connector (claude.ai custom connectors and other MCP clients).
-- Public clients with PKCE (S256) and dynamic client registration. Codes and tokens are
-- stored only as SHA-256 hashes. Access tokens (sfo_...) are accepted anywhere an account
-- key (sfb_...) is, so every existing RPC works unchanged with an OAuth token.

create table if not exists public.oauth_clients (
  client_id     text primary key,
  client_name   text not null,
  redirect_uris jsonb not null,
  created_at    timestamptz not null default now()
);

create table if not exists public.oauth_codes (
  code_hash      bytea primary key,
  client_id      text not null references public.oauth_clients(client_id),
  account_id     uuid not null references public.accounts(id),
  redirect_uri   text not null,
  code_challenge text not null,
  expires_at     timestamptz not null,
  used           boolean not null default false
);

create table if not exists public.oauth_tokens (
  id               uuid primary key default gen_random_uuid(),
  client_id        text not null references public.oauth_clients(client_id),
  account_id       uuid not null references public.accounts(id),
  access_hash      bytea not null unique,
  refresh_hash     bytea not null unique,
  access_expires   timestamptz not null,
  refresh_expires  timestamptz not null,
  revoked          boolean not null default false,
  created_at       timestamptz not null default now()
);

alter table public.oauth_clients enable row level security;
alter table public.oauth_codes   enable row level security;
alter table public.oauth_tokens  enable row level security;
revoke all on public.oauth_clients, public.oauth_codes, public.oauth_tokens from anon, authenticated;

insert into public.app_config(key, value) values
  ('oauth_code_seconds',     '600'),
  ('oauth_access_seconds',   '86400'),
  ('oauth_refresh_days',     '90')
on conflict (key) do nothing;

-- Account keys (sfb_) and OAuth access tokens (sfo_) both resolve to an account.
create or replace function public._account(p_api_key text) returns public.accounts
language plpgsql stable security definer set search_path = public as $$
declare a public.accounts;
begin
  if p_api_key like 'sfo\_%' then
    select acc.* into a
      from public.oauth_tokens t join public.accounts acc on acc.id = t.account_id
     where t.access_hash = public._hash(p_api_key) and not t.revoked and t.access_expires > now();
    if not found then
      raise exception 'invalid_token' using hint = 'The sign-in has expired. Reconnect SpareFlops in Claude.';
    end if;
    return a;
  end if;
  if p_api_key is null or p_api_key not like 'sfb\_%' then
    raise exception 'invalid_key' using hint = 'Use an account key that starts with sfb_.';
  end if;
  select * into a from public.accounts where key_hash = public._hash(p_api_key);
  if not found then
    raise exception 'invalid_key' using hint = 'No account has this key.';
  end if;
  return a;
end $$;

-- A redirect URI must be https, or http on localhost/127.0.0.1 (desktop clients).
create or replace function public._oauth_redirect_ok(p_uri text) returns boolean
language sql immutable set search_path = public as $$
  select p_uri ~ '^https://[^/\s]+(/[^\s#]*)?$'
      or p_uri ~ '^http://(localhost|127\.0\.0\.1)(:[0-9]+)?(/[^\s#]*)?$'
$$;

create or replace function public.oauth_register(p_redirect_uris jsonb, p_client_name text default null) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare v_id text := 'sfc_' || encode(extensions.gen_random_bytes(16), 'hex'); u text;
begin
  if p_redirect_uris is null or jsonb_typeof(p_redirect_uris) <> 'array'
     or jsonb_array_length(p_redirect_uris) not between 1 and 10 then
    raise exception 'invalid_redirect_uri' using hint = 'Give 1 to 10 redirect_uris.';
  end if;
  for u in select jsonb_array_elements_text(p_redirect_uris) loop
    if length(u) > 500 or not public._oauth_redirect_ok(u) then
      raise exception 'invalid_redirect_uri' using hint = 'Redirect URIs must be https, or http on localhost.';
    end if;
  end loop;
  insert into public.oauth_clients(client_id, client_name, redirect_uris)
  values (v_id, left(coalesce(nullif(btrim(p_client_name), ''), 'MCP client'), 80), p_redirect_uris);
  return jsonb_build_object('client_id', v_id, 'client_name', left(coalesce(nullif(btrim(p_client_name), ''), 'MCP client'), 80),
                            'redirect_uris', p_redirect_uris);
end $$;

-- Checked before showing the approval page; returns the client's name for display.
create or replace function public.oauth_check_client(p_client_id text, p_redirect_uri text) returns jsonb
language plpgsql stable security definer set search_path = public as $$
declare c public.oauth_clients;
begin
  select * into c from public.oauth_clients where client_id = p_client_id;
  if not found then raise exception 'invalid_client' using hint = 'Unknown client. Add the connector again.'; end if;
  if not (c.redirect_uris ? p_redirect_uri) then
    raise exception 'invalid_redirect_uri' using hint = 'That redirect address is not registered for this client.';
  end if;
  return jsonb_build_object('client_id', c.client_id, 'client_name', c.client_name);
end $$;

-- The account owner approves: their account key proves it's them. Returns a one-time code.
create or replace function public.oauth_approve(p_api_key text, p_client_id text, p_redirect_uri text, p_code_challenge text) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare a public.accounts; v_code text := 'sfa_' || encode(extensions.gen_random_bytes(24), 'hex');
begin
  if p_api_key is null or p_api_key not like 'sfb\_%' then
    raise exception 'invalid_key' using hint = 'Approve with your account key (sfb_...).';
  end if;
  a := public._account(p_api_key);
  perform public.oauth_check_client(p_client_id, p_redirect_uri);
  if p_code_challenge is null or p_code_challenge !~ '^[A-Za-z0-9_-]{43}$' then
    raise exception 'invalid_request' using hint = 'A PKCE S256 code_challenge is required.';
  end if;
  insert into public.oauth_codes(code_hash, client_id, account_id, redirect_uri, code_challenge, expires_at)
  values (public._hash(v_code), p_client_id, a.id, p_redirect_uri, p_code_challenge,
          now() + make_interval(secs => public._cfg_int('oauth_code_seconds')));
  return jsonb_build_object('code', v_code, 'display_name', a.display_name);
end $$;

create or replace function public._oauth_issue(p_client_id text, p_account_id uuid) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare v_access text := 'sfo_' || encode(extensions.gen_random_bytes(24), 'hex');
        v_refresh text := 'sfr_' || encode(extensions.gen_random_bytes(24), 'hex');
        v_secs bigint := public._cfg_int('oauth_access_seconds');
begin
  insert into public.oauth_tokens(client_id, account_id, access_hash, refresh_hash, access_expires, refresh_expires)
  values (p_client_id, p_account_id, public._hash(v_access), public._hash(v_refresh),
          now() + make_interval(secs => v_secs),
          now() + make_interval(days => public._cfg_int('oauth_refresh_days')::integer));
  return jsonb_build_object('access_token', v_access, 'token_type', 'Bearer', 'expires_in', v_secs,
                            'refresh_token', v_refresh, 'scope', 'spareflops');
end $$;

-- p_challenge is BASE64URL(SHA256(code_verifier)), computed by the connector from the verifier.
create or replace function public.oauth_exchange(p_code text, p_client_id text, p_redirect_uri text, p_challenge text) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare c public.oauth_codes;
begin
  select * into c from public.oauth_codes where code_hash = public._hash(coalesce(p_code, '')) for update;
  if not found or c.used or c.expires_at < now() or c.client_id <> p_client_id or c.redirect_uri <> p_redirect_uri then
    raise exception 'invalid_grant' using hint = 'The code is invalid, used or expired.';
  end if;
  update public.oauth_codes set used = true where code_hash = c.code_hash;
  if p_challenge is distinct from c.code_challenge then
    -- Returned, not raised, so the code stays burnt (a raise would roll back the update).
    return jsonb_build_object('error', 'invalid_grant', 'error_description', 'PKCE verification failed.');
  end if;
  return public._oauth_issue(c.client_id, c.account_id);
end $$;

create or replace function public.oauth_refresh(p_refresh_token text, p_client_id text) returns jsonb
language plpgsql volatile security definer set search_path = public as $$
declare t public.oauth_tokens;
begin
  select * into t from public.oauth_tokens where refresh_hash = public._hash(coalesce(p_refresh_token, '')) for update;
  if not found or t.revoked or t.refresh_expires < now() or t.client_id <> p_client_id then
    raise exception 'invalid_grant' using hint = 'The refresh token is invalid or expired.';
  end if;
  update public.oauth_tokens set revoked = true where id = t.id;   -- rotate
  return public._oauth_issue(t.client_id, t.account_id);
end $$;

revoke all on function public._oauth_redirect_ok(text), public._oauth_issue(text, uuid) from public, anon, authenticated;
grant execute on function
  public.oauth_register(jsonb, text),
  public.oauth_check_client(text, text),
  public.oauth_approve(text, text, text, text),
  public.oauth_exchange(text, text, text, text),
  public.oauth_refresh(text, text)
to anon, authenticated;

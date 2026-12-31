-- Pin search_path on the last helper and keep expire_stale internal (other RPCs call it).
alter function public._est_tokens(integer) set search_path = public;
revoke execute on function public.expire_stale() from anon, authenticated;

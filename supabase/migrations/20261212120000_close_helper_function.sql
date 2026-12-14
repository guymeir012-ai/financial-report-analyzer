-- Supabase's own helper public.rls_auto_enable() switches row level security on for every new
-- table (the project option "Enable RLS on new tables automatically"). It runs by itself when a
-- table is created, and nobody has to call it. By default it is reachable through the API, which
-- the project's Security Advisor reports. Close it to every caller of the API.
do $$
begin
  if to_regprocedure('public.rls_auto_enable()') is not null then
    execute 'revoke execute on function public.rls_auto_enable() from public, anon, authenticated';
  end if;
end
$$;

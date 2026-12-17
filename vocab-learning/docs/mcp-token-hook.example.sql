-- MANUAL CONFIGURATION EXAMPLE ONLY. Not an app migration; never run automatically.
-- Replace the dedicated OAuth client ID below before using this function.
-- If the project already has a Custom Access Token Hook, merge the audience rule
-- into that hook instead of replacing it or losing its existing claims.
-- Enable this function through Supabase Auth Hooks only after reviewing the rule.
create or replace function public.vocab_mcp_token_hook(event jsonb)
returns jsonb
language plpgsql
stable
set search_path = ''
as $$
declare
  claims jsonb := event -> 'claims';
  oauth_client text := coalesce(event ->> 'client_id', claims ->> 'client_id');
begin
  if oauth_client = 'REPLACE_WITH_DEDICATED_MCP_OAUTH_CLIENT_ID' then
    claims := jsonb_set(claims, '{aud}', '"https://www.tungdinh244.site/api/mcp"'::jsonb);
  end if;
  return jsonb_build_object('claims', claims);
end;
$$;

revoke execute on function public.vocab_mcp_token_hook(jsonb) from public, anon, authenticated;
grant execute on function public.vocab_mcp_token_hook(jsonb) to supabase_auth_admin;

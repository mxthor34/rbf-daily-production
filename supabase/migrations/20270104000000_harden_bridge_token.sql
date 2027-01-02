-- RBF: enforce a single bridge token row and add a rotation helper.

delete from public._token_rotation
 where ctid not in (select min(ctid) from public._token_rotation);

alter table public._token_rotation
  add column if not exists id uuid default gen_random_uuid();

do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conname = 'token_rotation_pkey' and conrelid = 'public._token_rotation'::regclass
  ) then
    alter table public._token_rotation add constraint token_rotation_pkey primary key (id);
  end if;
  if not exists (
    select 1 from pg_constraint
    where conname = 'token_rotation_token_unique' and conrelid = 'public._token_rotation'::regclass
  ) then
    alter table public._token_rotation add constraint token_rotation_token_unique unique (token);
  end if;
end $$;

create or replace function private.rotate_bridge_token()
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_token text;
begin
  v_token := encode(extensions.gen_random_bytes(32), 'hex');
  delete from public._token_rotation;
  insert into public._token_rotation (token) values (v_token);
  return v_token;
end;
$$;

revoke all on function private.rotate_bridge_token() from public, anon, authenticated;
grant execute on function private.rotate_bridge_token() to service_role;

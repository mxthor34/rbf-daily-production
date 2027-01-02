-- RBF: prevent version-lock DoS on daily_production rows.

create or replace function public.guard_production_version()
returns trigger
language plpgsql
as $$
begin
  if new.version < old.version then
    raise exception 'stale submission version for record %', old.record_id;
  end if;
  if new.version > old.version + 1 then
    raise exception 'version jump too large for record %', old.record_id;
  end if;
  new.updated_at := now();
  return new;
end;
$$;

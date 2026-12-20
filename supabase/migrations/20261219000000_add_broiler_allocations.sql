-- Add per-flock broiler feed/mortality allocations (up to 4 flocks per daily report).
alter table public.daily_production
  add column if not exists broiler_allocations jsonb not null default '[]'::jsonb;

-- Server-side validation: at most 4 allocations.
create or replace function public.validate_production_row()
returns trigger language plpgsql set search_path = '' as $$
begin
  if new.employee_code is null or length(btrim(new.employee_code)) not between 1 and 64 then
    raise exception 'Employee code must be 1-64 characters';
  end if;
  if new.work_date is null or new.work_date < date '2020-01-01'
     or new.work_date > current_date + 1 then
    raise exception 'Work date is out of range';
  end if;
  if new.broiler_feed_lbs < 0 or new.broiler_feed_lbs > 50000 then raise exception 'Broiler feed out of range'; end if;
  if new.layer_feed_lbs < 0 or new.layer_feed_lbs > 50000 then raise exception 'Layer feed out of range'; end if;
  if new.layer_mortality_count < 0 or new.layer_mortality_count > 100000 then raise exception 'Layer mortality out of range'; end if;
  if new.broiler_mortality_count < 0 or new.broiler_mortality_count > 100000 then raise exception 'Broiler mortality out of range'; end if;
  if new.eggs_collected < 0 or new.eggs_collected > 500000 then raise exception 'Eggs collected out of range'; end if;
  if new.hours_worked < 0 or new.hours_worked > 24 then raise exception 'Hours worked out of range'; end if;
  if new.broiler_labor_hours < 0 or new.broiler_labor_hours > 24 then raise exception 'Broiler labor hours out of range'; end if;
  if new.layer_labor_hours < 0 or new.layer_labor_hours > 24 then raise exception 'Layer labor hours out of range'; end if;
  if new.egg_wash_pack_hours < 0 or new.egg_wash_pack_hours > 24 then raise exception 'Egg-wash/pack hours out of range'; end if;
  if jsonb_typeof(new.broiler_allocations) <> 'array' then raise exception 'broiler_allocations must be an array'; end if;
  if jsonb_array_length(new.broiler_allocations) > 4 then raise exception 'At most 4 flock allocations per report'; end if;
  if new.version is null or new.version < 1 or new.version > 1000000 then raise exception 'Version out of range'; end if;
  return new;
end;
$$;

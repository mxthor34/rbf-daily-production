-- RBF: enforce storage path convention on production_media.

create or replace function rbf.validate_production_media()
returns trigger language plpgsql set search_path = '' as $$
begin
  if new.employee_code is null or length(btrim(new.employee_code)) not between 1 and 64 then
    raise exception 'Employee code must be 1-64 characters';
  end if;
  if new.work_date is null or new.work_date < date '2020-01-01'
     or new.work_date > current_date + 1 then
    raise exception 'Work date is out of range';
  end if;
  if new.size_bytes is not null and (new.size_bytes < 0 or new.size_bytes > 104857600) then
    raise exception 'Clip size must be <= 100 MB';
  end if;
  if new.duration_sec is not null and (new.duration_sec < 0 or new.duration_sec > 120) then
    raise exception 'Clip duration must be <= 120 seconds';
  end if;
  if new.mime_type is not null and new.mime_type not in
     ('video/mp4','video/quicktime','video/webm','video/x-m4v') then
    raise exception 'Unsupported clip MIME type';
  end if;
  if new.storage_path is null or new.storage_path !~ '^(raw|final)/' or new.storage_path like '%..%' then
    raise exception 'Invalid storage path';
  end if;
  return new;
end;
$$;

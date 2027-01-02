-- RBF: identity fields on production_media are immutable after upload.

create or replace function rbf.protect_production_media_identity()
returns trigger language plpgsql set search_path = '' as $$
begin
  if new.employee_code is distinct from old.employee_code
     or new.work_date is distinct from old.work_date then
    raise exception 'Employee code and work date cannot be changed after upload';
  end if;
  return new;
end;
$$;

drop trigger if exists production_media_identity_guard on rbf.production_media;
create trigger production_media_identity_guard
before update on rbf.production_media
for each row execute function rbf.protect_production_media_identity();

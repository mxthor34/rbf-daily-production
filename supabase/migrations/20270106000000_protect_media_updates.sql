-- RBF: keep anonymous PWA uploads but prevent tampering with uploaded clip
-- identity/metadata; only lifecycle fields may change after upload.

create or replace function rbf.protect_production_media_update()
returns trigger language plpgsql set search_path = '' as $$
begin
  if new.employee_code is distinct from old.employee_code
     or new.work_date is distinct from old.work_date
     or new.storage_path is distinct from old.storage_path
     or new.bucket is distinct from old.bucket
     or new.size_bytes is distinct from old.size_bytes
     or new.mime_type is distinct from old.mime_type
     or new.sha256 is distinct from old.sha256
     or new.original_name is distinct from old.original_name
     or new.record_id is distinct from old.record_id then
    raise exception 'Uploaded clip identity/metadata cannot be changed';
  end if;
  return new;
end;
$$;

drop trigger if exists production_media_update_guard on rbf.production_media;
create trigger production_media_update_guard
before update on rbf.production_media
for each row execute function rbf.protect_production_media_update();

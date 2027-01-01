-- RBF Daily Production — per-clip caption text overlay.
alter table rbf.production_media
  add column if not exists caption text;

-- Allow anon to update caption (already has update policy).
-- No other changes needed; production_media update policy covers it.

-- RBF Daily Production — allow TikTok as a social_posts platform.
alter table rbf.social_posts
  drop constraint if exists social_posts_platform_check;
alter table rbf.social_posts
  add constraint social_posts_platform_check
  check (platform in ('instagram', 'youtube', 'tiktok'));
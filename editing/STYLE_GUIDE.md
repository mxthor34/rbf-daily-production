# RBF Daily Production Log — Editing Framework

Companion to `style_guide.v1.json` (machine-readable preset consumed by `worker/process.py`).
This document is the human-readable source of truth for the visual/structural rules.

## Format
- **Aspect ratio:** 9:16 (1080×1920), Reels/Shorts only for now.
- **Frame rate:** 30 fps.
- **Codec:** H.264 (libx264, CRF 23, fast preset) + AAC 128 kbps.

## Structure
- **Clip order:** chronological by upload time (`created_at` ascending).
- **Hard cuts only** — no fades, no crossfades, no transitions.
- **Intro caption:** for the first 5 seconds, a caption at the top of the frame reads "chicken farm log - off-season layer hen flocks".
- **Per-clip captions:** optional text field per clip, overlayed on that specific clip (top area, below intro). Blank = no caption.
- **No music** — keep original farm audio only (ambient sound is the point).
- **One clip per source file;** clips are normalized (scale + pad to 9:16, fps 30) but never cropped.

## Timing
- Per-clip max: 30 s. A longer clip should be rejected at upload (PWA) and re-trimmed by the employee.
- Total video max: 90 s. If the sum exceeds it, skip processing and warn (do not silently truncate).
- **Counter caption (date / eggs / feed lbs / labor hrs) shown only in the final 10 seconds**, bottom-center, black box.
- **YouTube channel logo** shown in the **top-right corner** during the final 10 seconds only.
- If no clips are uploaded for a day, **skip the video entirely** — no empty post.

## Audio
- Keep original clip audio. Do not add music, voiceover, or sound effects.
- Normalize loudness lightly (loudnorm) so clips match in volume.

## Overlays
- Counter caption: `{date} | Eggs: {eggs} | Feed: {feed} lbs | Labor: {labor} hrs`.
  - Font size 30, positioned at ~78% down the frame (slightly higher than before).
- Counters come from the daily production log (aggregated across employees for that date).
- Logo: top-right, ~15% width, 85% opacity, final 10 s.

## Thumbnail
- Extracted from the final 10 seconds of the finished video, so the counter caption + date are visible.

## Title
- YouTube/IG title: `chicken farm log [JJJ]` where `[JJJ]` is the 5-digit Julian date (YYDDD) of the work date.

## Description / Caption
- Caption includes date, egg count, feed (lbs/day), labor (hours).
- Video description features the farm store link:
  `FARM STORE: https://pamplinpoultry.square.site/`
- Hashtags appended at the end.

## Content rules (do not post)
- No human faces.
- No license plates.
- No injured animals.
- Nothing that could read as an animal-welfare issue.
- Employees are responsible for what they upload; the pipeline does not auto-blur.

## Posting
- Hold the finished video for **24 hours** before auto-posting (manual approval can bypass).
- Privacy: unlisted on YouTube initially; switch to public once comfortable.
- Caption template includes date, egg count, feed (lbs/day), labor (hours), plus hashtags.
- Group YouTube uploads into the "RBF Daily Production Log" playlist.

## Platform
- 9:16 Reels/Shorts only for now. No 16:9 variant yet.
- Instagram: Reels, share to feed.
- YouTube: Shorts-eligible (≤60 s) when under 60 s; otherwise regular video. Privacy: public.
- TikTok: direct post, public, duet/stitch/comment enabled.

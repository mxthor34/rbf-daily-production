#!/usr/bin/env python3
"""RBF Daily Production — ffmpeg editing pipeline (Phase 2).

Turns a day's uploaded clips into one edited MP4 per the style guide.
Posting (Phase 3) and retention are handled by the caller (run.py / retention.py).

Requires `ffmpeg` + `ffprobe` on PATH (set FFMPEG_BIN / FFPROBE_BIN to override).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STYLE_DEFAULT = os.path.join(HERE, "editing", "style_guide.v1.json")

FFMPEG = os.environ.get("FFMPEG_BIN", "ffmpeg")
FFPROBE = os.environ.get("FFPROBE_BIN", "ffprobe")


def load_style(path=None):
    with open(path or STYLE_DEFAULT, encoding="utf-8") as f:
        return json.load(f)


def have_ffmpeg():
    return shutil.which(FFMPEG) is not None and shutil.which(FFPROBE) is not None


def run_ffmpeg(args, cwd=None, capture=False):
    cmd = [FFMPEG, "-y"] + args
    print("  ffmpeg: " + " ".join(cmd))
    res = subprocess.run(cmd, cwd=cwd, capture_output=capture, text=True)
    if res.returncode != 0:
        if capture:
            print(res.stderr, file=sys.stderr)
        raise RuntimeError("ffmpeg failed (rc=%d)" % res.returncode)
    return res


def ffprobe_duration(path):
    cmd = [FFPROBE, "-v", "error", "-show_entries", "format=duration",
           "-of", "default=noprint_wrappers=1:nokey=1", path]
    out = subprocess.check_output(cmd, text=True).strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


def normalize_clip(src, dst, style, caption=None):
    w, h, fps = style["width"], style["height"], style["fps"]
    scale = style["clip_normalization"]["scale"]
    vf = "scale=%s,pad=%d:%d:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=%d" % (scale, w, h, fps)

    # Per-clip caption overlay (optional).
    cc = style.get("clip_caption", {})
    if caption and cc.get("enabled"):
        cap_esc = str(caption).replace(":", "\\:").replace("'", "\\'")
        cc_fs = cc.get("font_size", 28)
        cc_y = cc.get("y", "h*0.12")
        cc_box = cc.get("box_color", "black@0.5")
        cc_fc = cc.get("font_color", "white")
        draw = ("drawtext=text='%s':fontsize=%d:fontcolor=%s:"
                "box=1:boxcolor=%s:boxborderw=8:x=(w-text_w)/2:y=%s" % (
                    cap_esc, cc_fs, cc_fc, cc_box, cc_y))
        vf = vf + "," + draw

    run_ffmpeg([
        "-i", src,
        "-vf", vf,
        "-c:v", style["video_codec"],
        "-preset", style["video_preset"],
        "-crf", str(style["video_crf"]),
        "-c:a", style["audio_codec"],
        "-b:a", style["audio_bitrate"],
        "-ar", str(style["audio_sample_rate"]),
        "-ac", "2",
        "-movflags", "+faststart",
        dst,
    ])


def concat_clips(clips, dst):
    if len(clips) == 1:
        shutil.copyfile(clips[0], dst)
        return
    # concat demuxer (hard cuts) — reliable baseline.
    list_path = dst + ".concat.txt"
    with open(list_path, "w", encoding="utf-8") as f:
        for c in clips:
            f.write("file '%s'\n" % os.path.abspath(c).replace("'", "'\\''"))
    run_ffmpeg([
        "-f", "concat", "-safe", "0",
        "-i", list_path,
        "-c:v", "libx264", "-preset", "fast", "-crf", "23",
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart",
        dst,
    ])
    try:
        os.remove(list_path)
    except OSError:
        pass


def add_intro_outro(video, dst, style):
    intro = style.get("intro_file")
    outro = style.get("outro_file")
    # Resolve relative to repo root.
    def resolve(p):
        if not p:
            return None
        if os.path.isabs(p):
            return p if os.path.exists(p) else None
        cand = os.path.join(HERE, p)
        return cand if os.path.exists(cand) else None

    intro_p = resolve(intro)
    outro_p = resolve(outro)
    clips = []
    if intro_p:
        clips.append(intro_p)
    clips.append(video)
    if outro_p:
        clips.append(outro_p)
    if len(clips) == 1:
        shutil.copyfile(video, dst)
        return
    concat_clips(clips, dst)


def add_overlays(video, dst, style, work_date, stats=None):
    stats = stats or {}
    w, h = style["width"], style["height"]
    dur_total = None
    try:
        dur_total = __import__("subprocess").check_output(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", video], text=True).strip()
        dur_total = float(dur_total)
    except Exception:
        dur_total = 60.0
    show_last = style.get("lower_third", {}).get("show_last_sec", 10)
    start_t = max(0.0, dur_total - show_last)

    # Caption text with counters (shown only in final N seconds).
    lt = style.get("lower_third", {})
    text_tpl = lt.get("text", "")
    text = (text_tpl.replace("{date}", work_date)
                    .replace("{eggs}", str(stats.get("eggs", "")))
                    .replace("{feed}", str(stats.get("feed", "")))
                    .replace("{labor}", str(stats.get("labor", ""))))
    text_esc = text.replace(":", "\\:").replace("'", "\\'")

    vf_parts = []
    # Intro caption (top of frame, first N seconds).
    ic = style.get("intro_caption", {})
    if ic.get("enabled"):
        ic_text = ic.get("text", "").replace(":", "\\:").replace("'", "\\'")
        ic_box = ic.get("box_color", "black@0.5")
        ic_fs = ic.get("font_size", 36)
        ic_y = ic.get("y", "h*0.06")
        ic_dur = ic.get("duration_sec", 5)
        ic_fc = ic.get("font_color", "white")
        ic_draw = ("drawtext=text='%s':fontsize=%d:fontcolor=%s:"
                   "box=1:boxcolor=%s:boxborderw=8:x=(w-text_w)/2:y=%s:"
                   "enable='between(t,0,%d)'" % (ic_text, ic_fs, ic_fc, ic_box, ic_y, ic_dur))
        vf_parts.append(ic_draw)

    if lt.get("enabled"):
        box = lt.get("box_color", "black@0.5")
        fs = lt.get("font_size", 30)
        y = lt.get("y", "h*0.90")
        fc = lt.get("font_color", "white")
        draw = ("drawtext=text='%s':fontsize=%d:fontcolor=%s:"
                "box=1:boxcolor=%s:boxborderw=8:x=(w-text_w)/2:y=%s:"
                "enable='between(t,%.2f,%.2f)'" % (text_esc, fs, fc, box, y, start_t, dur_total))
        vf_parts.append(draw)

    wm = style.get("watermark_file")
    wm_path = None
    if wm:
        wm_path = wm if os.path.isabs(wm) else os.path.join(HERE, wm)
        if not os.path.exists(wm_path):
            wm_path = None

    if wm_path:
        scale_w = int(w * style.get("watermark_scale", 0.15))
        opacity = style.get("watermark_opacity", 0.85)
        wm_start = max(0.0, dur_total - style.get("watermark_show_last_sec", 10))
        # overlay only in last N seconds
        fc = ("[1:v]scale=%d:-1,format=rgba,colorchannelmixer=aa=%s[wm];"
              "[0:v][wm]overlay=W-w-24:24:enable='between(t,%.2f,%.2f)'" % (scale_w, opacity, wm_start, dur_total))
        if vf_parts:
            fc = fc + "," + ",".join(vf_parts)
        run_ffmpeg([
            "-i", video,
            "-i", wm_path,
            "-filter_complex", fc,
            "-c:v", style["video_codec"],
            "-preset", style["video_preset"],
            "-crf", str(style["video_crf"]),
            "-c:a", "copy",
            "-shortest",
            dst,
        ])
    elif vf_parts:
        run_ffmpeg([
            "-i", video,
            "-vf", ",".join(vf_parts),
            "-c:v", style["video_codec"],
            "-preset", style["video_preset"],
            "-crf", str(style["video_crf"]),
            "-c:a", "copy",
            dst,
        ])
    else:
        shutil.copyfile(video, dst)


def mix_music(video, dst, style):
    music = style.get("music_bed_file")
    path = None
    if music:
        path = music if os.path.isabs(music) else os.path.join(HERE, music)
        if not os.path.exists(path):
            path = None
    if not path:
        shutil.copyfile(video, dst)
        return
    vol = style.get("music_bed_volume", 0.12)
    # Loop music to video length, mix with original audio (ducked).
    run_ffmpeg([
        "-i", video,
        "-stream_loop", "-1", "-i", path,
        "-filter_complex",
        ("[1:a]volume=%f[bed];"
         "[0:a][bed]amix=inputs=2:duration=first:dropout_transition=2[aout]") % vol,
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy",
        "-c:a", style["audio_codec"],
        "-b:a", style["audio_bitrate"],
        "-shortest",
        dst,
    ])


def make_thumbnail(video, dst):
    # Thumbnail = a frame from the final 10 seconds, so the burned-in
    # counter caption + date are visible.
    try:
        dur = float(__import__("subprocess").check_output(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", video], text=True).strip())
    except Exception:
        dur = 10.0
    seek = max(0.0, dur - 5.0)  # 5s before end -> inside the final 10s window
    run_ffmpeg([
        "-ss", "%.2f" % seek,
        "-i", video,
        "-frames:v", "1",
        "-q:v", "2",
        "-update", "1",
        dst,
    ])


def fetch_production_stats(cfg, work_date):
    import urllib.request, json
    url = cfg["supabase_url"].rstrip("/") + "/rest/v1/daily_production?work_date=eq.%s&select=eggs_collected,broiler_feed_lbs,layer_feed_lbs,broiler_labor_hours,layer_labor_hours,egg_wash_pack_hours" % work_date
    headers = {
        "apikey": cfg["supabase_anon_key"],
        "Authorization": "Bearer " + (os.environ.get("RBF_SERVICE_ROLE_KEY") or cfg["supabase_anon_key"]),
        "Accept": "application/json",
        "Accept-Profile": "rbf",
    }
    if cfg.get("bridge_token"):
        headers["x-bridge-token"] = cfg["bridge_token"]
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=30) as resp:
            rows = json.loads(resp.read().decode("utf-8"))
    except Exception:
        rows = []
    eggs = sum((r.get("eggs_collected") or 0) for r in rows)
    feed = sum((r.get("broiler_feed_lbs") or 0) + (r.get("layer_feed_lbs") or 0) for r in rows)
    labor = sum((r.get("broiler_labor_hours") or 0) + (r.get("layer_labor_hours") or 0) + (r.get("egg_wash_pack_hours") or 0) for r in rows)
    return {"eggs": eggs, "feed": round(feed, 1), "labor": round(labor, 1)}


def process_clips(clip_paths, work_date, style, out_dir, dry_run=False, stats=None, captions=None):
    """Returns dict: {final_path, thumb_path, duration}."""
    captions = captions or []
    if not have_ffmpeg():
        raise RuntimeError("ffmpeg/ffprobe not found. Install ffmpeg or set FFMPEG_BIN/FFPROBE_BIN.")
    os.makedirs(out_dir, exist_ok=True)
    # 1. normalize
    norm = []
    for i, p in enumerate(clip_paths):
        d = os.path.join(out_dir, "norm_%02d.mp4" % i)
        normalize_clip(p, d, style, caption=captions[i] if i < len(captions) else None)
        norm.append(d)
    # 2. concat
    base = os.path.join(out_dir, "base.mp4")
    concat_clips(norm, base)
    # 3. intro/outro
    with_io = os.path.join(out_dir, "with_io.mp4")
    add_intro_outro(base, with_io, style)
    # 4. overlays
    overlaid = os.path.join(out_dir, "overlaid.mp4")
    add_overlays(with_io, overlaid, style, work_date, stats=stats)
    # 5. music
    final = os.path.join(out_dir, "final.mp4")
    mix_music(overlaid, final, style)
    # 6. thumbnail
    thumb = os.path.join(out_dir, "thumb.jpg")
    try:
        make_thumbnail(final, thumb)
    except Exception as e:
        print("  thumbnail failed: %s" % e, file=sys.stderr)
        thumb = None
    dur = ffprobe_duration(final)
    return {"final_path": final, "thumb_path": thumb, "duration": dur}


def create_signed_url(cfg, bucket, path, expires_in=3600):
    import urllib.request, json
    url = cfg["supabase_url"].rstrip("/") + "/storage/v1/object/sign/" + bucket + "/" + path
    data = json.dumps({"expiresIn": expires_in}).encode("utf-8")
    headers = {
        "apikey": cfg["supabase_anon_key"],
        "Authorization": "Bearer " + (os.environ.get("RBF_SERVICE_ROLE_KEY") or cfg["supabase_anon_key"]),
        "Content-Type": "application/json",
    }
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        j = json.loads(resp.read().decode("utf-8"))
    signed = j.get("signedURL") or j.get("signedUrl")
    if signed and not signed.startswith("http"):
        signed = cfg["supabase_url"].rstrip("/") + signed
    return signed


def fetch_media(cfg, work_date):
    import urllib.request, json
    url = cfg["supabase_url"].rstrip("/") + "/rest/v1/production_media?work_date=eq.%s&status=in.(uploaded,processing)&select=*&order=created_at.asc" % work_date
    headers = {
        "apikey": cfg["supabase_anon_key"],
        "Authorization": "Bearer " + (os.environ.get("RBF_SERVICE_ROLE_KEY") or cfg["supabase_anon_key"]),
        "Accept": "application/json",
        "Accept-Profile": "rbf",
    }
    if cfg.get("bridge_token"):
        headers["x-bridge-token"] = cfg["bridge_token"]
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download_clip(cfg, media_row, dest_dir):
    import urllib.request
    bucket = media_row.get("bucket", "rbf-production-clips")
    path = media_row["storage_path"]
    url = cfg["supabase_url"].rstrip("/") + "/storage/v1/object/" + bucket + "/" + path
    headers = {
        "apikey": cfg["supabase_anon_key"],
        "Authorization": "Bearer " + (os.environ.get("RBF_SERVICE_ROLE_KEY") or cfg["supabase_anon_key"]),
    }
    if cfg.get("bridge_token"):
        headers["x-bridge-token"] = cfg["bridge_token"]
    os.makedirs(dest_dir, exist_ok=True)
    ext = (media_row.get("original_name") or "clip.mp4").split(".")[-1]
    out = os.path.join(dest_dir, "%s.%s" % (media_row["id"], ext))
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as resp, open(out, "wb") as f:
        shutil.copyfileobj(resp, f)
    return out


def upsert_social_post(cfg, work_date, platform, style_version, final_path, status, error=None, external_id=None, external_url=None, thumbnail_path=None):
    import urllib.request, json
    url = cfg["supabase_url"].rstrip("/") + "/rest/v1/social_posts"
    payload = {
        "work_date": work_date,
        "platform": platform,
        "status": status,
        "style_version": style_version,
        "final_path": final_path,
        "error": error,
    }
    if external_id is not None:
        payload["external_id"] = external_id
    if external_url is not None:
        payload["external_url"] = external_url
    if thumbnail_path is not None:
        payload["thumbnail_path"] = thumbnail_path
    data = json.dumps(payload).encode("utf-8")
    # upsert by (work_date, platform)
    headers = {
        "apikey": cfg["supabase_anon_key"],
        "Authorization": "Bearer " + (os.environ.get("RBF_SERVICE_ROLE_KEY") or cfg["supabase_anon_key"]),
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Accept-Profile": "rbf",
        "Content-Profile": "rbf",
        "Prefer": "resolution=merge-duplicates,return=minimal",
    }
    req = urllib.request.Request(url + "?on_conflict=work_date,platform", data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return True
    except Exception as e:
        print("  social_posts upsert failed: %s" % e, file=sys.stderr)
        return False


def run_date(cfg, work_date, style, dry_run=False, out_dir=None):
    print("Processing %s (dry_run=%s)" % (work_date, dry_run))
    media = fetch_media(cfg, work_date)
    if not media:
        print("  no clips for this date — skipping.")
        return {"skipped": True}
    print("  %d clip(s)" % len(media))

    tmp = out_dir or tempfile.mkdtemp(prefix="rbf-edit-")
    os.makedirs(tmp, exist_ok=True)
    clip_paths = []
    captions = []
    for m in media:
        try:
            p = download_clip(cfg, m, os.path.join(tmp, "raw"))
            clip_paths.append(p)
            captions.append(m.get("caption") or "")
            print("  downloaded %s" % p)
        except Exception as e:
            print("  download failed for %s: %s" % (m.get("id"), e), file=sys.stderr)

    if not clip_paths:
        print("  no clips downloaded — aborting.")
        return {"error": "no clips downloaded"}

    stats = fetch_production_stats(cfg, work_date)
    result = process_clips(clip_paths, work_date, style, os.path.join(tmp, "work"), dry_run=dry_run, stats=stats, captions=captions)
    print("  final: %s (%.1fs)" % (result["final_path"], result["duration"]))

    if dry_run:
        print("  [dry-run] final kept at %s" % result["final_path"])
        return {"dry_run": True, "final_path": result["final_path"], "duration": result["duration"]}

    # Real run (Phase 2): record a pending social_posts row with final_path.
    # Actual posting happens in Phase 3. Raw clips are retained-cleanup eligible.
    # Upload final video to storage (so posting/retention can access it).
    final_storage_path = "final/%s/daily-%s.mp4" % (work_date, work_date)
    try:
        import urllib.request
        with open(result["final_path"], "rb") as f:
            data = f.read()
        url_up = cfg["supabase_url"].rstrip("/") + "/storage/v1/object/rbf-production-final/" + final_storage_path
        headers = {
            "apikey": cfg["supabase_anon_key"],
            "Authorization": "Bearer " + (os.environ.get("RBF_SERVICE_ROLE_KEY") or cfg["supabase_anon_key"]),
            "Content-Type": "video/mp4",
            "x-upsert": "true",
        }
        req = urllib.request.Request(url_up, data=data, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=120) as resp:
            if resp.status in (200, 201):
                print("  uploaded final %s" % final_storage_path)
            else:
                final_storage_path = None
    except Exception as e:
        print("  final upload failed: %s" % e, file=sys.stderr)
        final_storage_path = None

    # Upload thumbnail if present.
    thumb_storage_path = None
    thumb_local = result.get("thumb_path")
    if thumb_local and os.path.exists(thumb_local):
        try:
            import urllib.request
            ext = "jpg"
            thumb_storage_path = "thumbs/%s/thumb.%s" % (work_date, ext)
            url = cfg["supabase_url"].rstrip("/") + "/storage/v1/object/rbf-production-final/" + thumb_storage_path
            with open(thumb_local, "rb") as f:
                data = f.read()
            headers = {
                "apikey": cfg["supabase_anon_key"],
                "Authorization": "Bearer " + (os.environ.get("RBF_SERVICE_ROLE_KEY") or cfg["supabase_anon_key"]),
                "Content-Type": "image/jpeg",
                "x-upsert": "true",
            }
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=60) as resp:
                if resp.status in (200, 201):
                    print("  uploaded thumbnail %s" % thumb_storage_path)
        except Exception as e:
            print("  thumbnail upload failed: %s" % e, file=sys.stderr)
            thumb_storage_path = None

    store_path = final_storage_path if final_storage_path else result["final_path"]
    status = "pending_approval" if os.environ.get("RBF_REQUIRE_APPROVAL", "1") == "1" else "pending"
    for platform in ("instagram", "youtube", "tiktok"):
        upsert_social_post(cfg, work_date, platform, style["version"], store_path, status,
                           thumbnail_path=thumb_storage_path)
    print("  recorded social_posts rows (status=%s) for instagram + youtube." % status)
    return {"final_path": result["final_path"], "duration": result["duration"]}
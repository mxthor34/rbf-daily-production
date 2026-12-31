"""Daily Production section for the Rogue Branch Farm dashboard.

Imported by gen_dashboard.py in the dashboard framework repo. Reads the CSV
mirrored from Supabase by bridge/poll_submissions.py and renders a self-contained
HTML section plus a JSON blob for window.DASH. RBF only; CPS never calls this.
"""
import csv
import datetime as dt
import json as _json
import urllib.request
import html as html_mod
import os

FIELDS = (
    "record_id", "farm", "work_date", "employee_code", "feed_lbs",
    "broiler_feed_lbs", "layer_feed_lbs",
    "chicks_died", "layer_mortality_count", "broiler_mortality_count",
    "eggs_collected", "hours_worked",
    "broiler_labor_hours", "layer_labor_hours", "egg_wash_pack_hours",
    "shelter1_moved", "shelter2_moved", "version", "updated_at",
)

PROD_CSS = """
.production{margin:0 32px 32px;background:#fff;border:1px solid #e4e9f0;border-radius:12px;padding:16px 18px}
.production h2{margin:0 0 2px;font-size:15px}
.production .prod-sub{color:#6b7787;font-size:12px;margin:0 0 12px}
.prod-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin:0 0 14px}
.prod-card{background:#f8fafc;border:1px solid #e4e9f0;border-radius:9px;padding:7px 11px}
.prod-card .label{font-size:9px;text-transform:uppercase;letter-spacing:.06em;color:#6b7787}
.prod-card .value{font-size:16px;font-weight:600;margin-top:2px;font-variant-numeric:tabular-nums}
.prod-card .hint{font-size:8px;color:#6b7787;margin-top:1px}
.prod-table{border-collapse:collapse;width:100%;font-size:12.5px;font-variant-numeric:tabular-nums}
.prod-table th,.prod-table td{text-align:right;padding:6px 10px;border-bottom:1px solid #edf0f4}
.prod-table th{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:#6b7787}
.prod-table th:first-child,.prod-table td:first-child{text-align:left}
.prod-table tr:last-child td{border-bottom:0}
.prod-note{color:#6b7787;font-size:11px;margin-top:10px}
.prod-empty{color:#94a3b8;font-style:italic;font-size:12px;padding:6px 0}
@media(max-width:900px){.production{margin:0 16px 24px}}
"""


# Current feed inventory on the farm (lbs). Daily production logs subtract from
# these as feed is used, so the scorecards track remaining stock.
# Starting inventory before all logged usage, so that after subtracting every
# daily production log the scorecard shows the current on-hand level:
#   broiler: 0 lbs on hand (0 used historically)
#   layer:   1970 lbs on hand (4910 lbs used historically)
BROILER_FEED_STOCK_LBS = 0.0
LAYER_FEED_STOCK_LBS = 6880.0


def _num(value, cast=float):
    try:
        raw = str(value).strip().replace(",", "")
        return cast(raw) if raw else 0
    except (TypeError, ValueError):
        return 0


def _bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "yes", "t", "y")


def _version(row):
    return _num(row.get("version"), int)


def fetch_records_from_supabase(url, key, schema="rbf"):
    """Fetch production records from Supabase REST API (Option 3: no CSV)."""
    records = []
    offset = 0
    page_size = 1000
    base = url.rstrip('/') + '/rest/v1/daily_production'
    while True:
        params = 'select=*&limit=%d&offset=%d&order=updated_at.asc' % (page_size, offset)
        headers = {
            'apikey': key,
            'Authorization': 'Bearer ' + key,
            'Accept': 'application/json',
            'Accept-Profile': schema,
        }
        # Bridge token for RLS-protected read access
        bridge_token = os.environ.get('RBF_BRIDGE_TOKEN', '')
        if bridge_token:
            headers['x-bridge-token'] = bridge_token
        req = urllib.request.Request(base + '?' + params, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                batch = _json.loads(resp.read().decode('utf-8'))
        except Exception:
            break
        if not batch:
            break
        records.extend(batch)
        if len(batch) < page_size:
            break
        offset += page_size
    return records


def fetch_media_from_supabase(url, key, schema="rbf"):
    """Fetch production_media rows from Supabase REST API."""
    records = []
    offset = 0
    page_size = 1000
    base = url.rstrip('/') + '/rest/v1/production_media'
    while True:
        params = 'select=*&limit=%d&offset=%d&order=created_at.asc' % (page_size, offset)
        headers = {
            'apikey': key,
            'Authorization': 'Bearer ' + key,
            'Accept': 'application/json',
            'Accept-Profile': schema,
        }
        bridge_token = __import__('os').environ.get('RBF_BRIDGE_TOKEN', '')
        if bridge_token:
            headers['x-bridge-token'] = bridge_token
        import urllib.request as _u
        req = _u.Request(base + '?' + params, headers=headers)
        try:
            with _u.urlopen(req, timeout=30) as resp:
                batch = _json.loads(resp.read().decode('utf-8'))
        except Exception:
            break
        if not batch:
            break
        records.extend(batch)
        if len(batch) < page_size:
            break
        offset += page_size
    return records


def fetch_posts_from_supabase(url, key, schema="rbf"):
    """Fetch social_posts rows from Supabase REST API."""
    records = []
    offset = 0
    page_size = 1000
    base = url.rstrip('/') + '/rest/v1/social_posts'
    while True:
        params = 'select=*&limit=%d&offset=%d&order=work_date.asc' % (page_size, offset)
        headers = {
            'apikey': key,
            'Authorization': 'Bearer ' + key,
            'Accept': 'application/json',
            'Accept-Profile': schema,
        }
        bridge_token = __import__('os').environ.get('RBF_BRIDGE_TOKEN', '')
        if bridge_token:
            headers['x-bridge-token'] = bridge_token
        import urllib.request as _u
        req = _u.Request(base + '?' + params, headers=headers)
        try:
            with _u.urlopen(req, timeout=30) as resp:
                batch = _json.loads(resp.read().decode('utf-8'))
        except Exception:
            break
        if not batch:
            break
        records.extend(batch)
        if len(batch) < page_size:
            break
        offset += page_size
    return records


def _signed_storage_url(url, key, bucket, path, expires_in=3600):
    import urllib.request, json, os
    endpoint = url.rstrip('/') + '/storage/v1/object/sign/' + bucket + '/' + path
    data = json.dumps({'expiresIn': expires_in}).encode('utf-8')
    headers = {
        'apikey': key,
        'Authorization': 'Bearer ' + (os.environ.get('RBF_SERVICE_ROLE_KEY') or os.environ.get('RBF_BRIDGE_TOKEN') or key),
        'Content-Type': 'application/json',
    }
    bt = os.environ.get('RBF_BRIDGE_TOKEN', '')
    if bt:
        headers['x-bridge-token'] = bt
    req = urllib.request.Request(endpoint, data=data, headers=headers, method='POST')
    with urllib.request.urlopen(req, timeout=30) as resp:
        j = json.loads(resp.read().decode('utf-8'))
    signed = j.get('signedURL') or j.get('signedUrl')
    if signed and not str(signed).startswith('http'):
        signed = url.rstrip('/') + str(signed)
    return signed or ''


def _normalize_supabase_row(raw):
    """Convert a Supabase JSON row to the same dict format as CSV rows."""
    def _str(v):
        if v is None:
            return ''
        if isinstance(v, bool):
            return 'true' if v else 'false'
        if isinstance(v, (list, dict)):
            return _json.dumps(v)
        return str(v)
    return {
        'record_id': _str(raw.get('record_id')),
        'farm': _str(raw.get('farm')),
        'work_date': _str(raw.get('work_date', ''))[:10],
        'employee_code': _str(raw.get('employee_code')),
        'feed_lbs': _str(raw.get('feed_lbs')),
        'broiler_feed_lbs': _str(raw.get('broiler_feed_lbs')),
        'layer_feed_lbs': _str(raw.get('layer_feed_lbs')),
        'chicks_died': _str(raw.get('chicks_died')),
        'layer_mortality_count': _str(raw.get('layer_mortality_count')),
        'broiler_mortality_count': _str(raw.get('broiler_mortality_count')),
        'eggs_collected': _str(raw.get('eggs_collected')),
        'hours_worked': _str(raw.get('hours_worked')),
        'broiler_labor_hours': _str(raw.get('broiler_labor_hours')),
        'layer_labor_hours': _str(raw.get('layer_labor_hours')),
        'egg_wash_pack_hours': _str(raw.get('egg_wash_pack_hours')),
        'shelter1_moved': _str(raw.get('shelter1_moved')),
        'shelter2_moved': _str(raw.get('shelter2_moved')),
        'version': _str(raw.get('version')),
        'updated_at': _str(raw.get('updated_at')),
        'broiler_allocations': _str(raw.get('broiler_allocations', [])),
    }


def read_records(csv_path=None, supabase_url=None, supabase_key=None):
    """Return one latest record per record_id, skipping malformed rows.

    If supabase_url and supabase_key are provided, fetches directly from
    Supabase (Option 3: no CSV intermediate). Otherwise reads from csv_path.
    """
    if supabase_url and supabase_key:
        raw_rows = fetch_records_from_supabase(supabase_url, supabase_key)
        by_id = {}
        for raw in raw_rows:
            raw = _normalize_supabase_row(raw)
            rid = (raw.get("record_id") or "").strip()
            work_date = (raw.get("work_date") or "").strip()
            if not rid or not work_date:
                continue
            try:
                dt.date.fromisoformat(work_date[:10])
            except ValueError:
                continue
            broiler = _num(raw.get("broiler_feed_lbs")) if (raw.get("broiler_feed_lbs") or "").strip() else _num(raw.get("feed_lbs"))
            layer = _num(raw.get("layer_feed_lbs"))
            legacy_feed = _num(raw.get("feed_lbs"))
            legacy_deaths = _num(raw.get("chicks_died"), int)
            layer_mort = _num(raw.get("layer_mortality_count"), int)
            broiler_mort = _num(raw.get("broiler_mortality_count"), int) if (raw.get("broiler_mortality_count") or "").strip() else legacy_deaths
            broiler_labor = _num(raw.get("broiler_labor_hours"))
            layer_labor = _num(raw.get("layer_labor_hours"))
            eggwash = _num(raw.get("egg_wash_pack_hours"))
            legacy_hours = _num(raw.get("hours_worked"))
            if broiler_labor == 0 and layer_labor == 0 and eggwash == 0 and legacy_hours > 0:
                broiler_labor = legacy_hours
            record = {
                "record_id": rid,
                "work_date": work_date[:10],
                "employee_code": (raw.get("employee_code") or "").strip(),
                "feed_lbs": legacy_feed or (broiler + layer),
                "broiler_feed_lbs": broiler,
                "layer_feed_lbs": layer,
                "layer_mortality_count": layer_mort,
                "broiler_mortality_count": broiler_mort,
                "chicks_died": legacy_deaths or (layer_mort + broiler_mort),
                "eggs_collected": _num(raw.get("eggs_collected"), int),
                "hours_worked": legacy_hours or (broiler_labor + layer_labor + eggwash),
                "broiler_labor_hours": broiler_labor,
                "layer_labor_hours": layer_labor,
                "egg_wash_pack_hours": eggwash,
                "shelter1_moved": _bool(raw.get("shelter1_moved")),
                "shelter2_moved": _bool(raw.get("shelter2_moved")),
                "version": _version(raw),
                "updated_at": (raw.get("updated_at") or "").strip(),
            }
            old = by_id.get(rid)
            if old is None or (record["version"], record["updated_at"]) > (
                old["version"], old["updated_at"]
            ):
                by_id[rid] = record
        return sorted(by_id.values(), key=lambda r: (r["work_date"], r["record_id"]))

    if not csv_path or not os.path.exists(csv_path):
        return []
    by_id = {}
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        for raw in csv.DictReader(f):
            rid = (raw.get("record_id") or "").strip()
            work_date = (raw.get("work_date") or "").strip()
            if not rid or not work_date:
                continue
            try:
                dt.date.fromisoformat(work_date[:10])
            except ValueError:
                continue
            # Older rows had only feed_lbs; treat that as broiler feed.
            broiler = _num(raw.get("broiler_feed_lbs")) if (raw.get("broiler_feed_lbs") or "").strip() else _num(raw.get("feed_lbs"))
            layer = _num(raw.get("layer_feed_lbs"))
            legacy_feed = _num(raw.get("feed_lbs"))
            # Older rows had only chicks_died; treat that as broiler mortality.
            legacy_deaths = _num(raw.get("chicks_died"), int)
            layer_mort = _num(raw.get("layer_mortality_count"), int)
            broiler_mort = _num(raw.get("broiler_mortality_count"), int) \
                if (raw.get("broiler_mortality_count") or "").strip() else legacy_deaths
            # Labor hours: new split fields; legacy hours_worked becomes broiler labor.
            broiler_labor = _num(raw.get("broiler_labor_hours"))
            layer_labor = _num(raw.get("layer_labor_hours"))
            eggwash = _num(raw.get("egg_wash_pack_hours"))
            legacy_hours = _num(raw.get("hours_worked"))
            if broiler_labor == 0 and layer_labor == 0 and eggwash == 0 and legacy_hours > 0:
                broiler_labor = legacy_hours
            record = {
                "record_id": rid,
                "work_date": work_date[:10],
                "employee_code": (raw.get("employee_code") or "").strip(),
                "feed_lbs": legacy_feed or (broiler + layer),
                "broiler_feed_lbs": broiler,
                "layer_feed_lbs": layer,
                "layer_mortality_count": layer_mort,
                "broiler_mortality_count": broiler_mort,
                "chicks_died": legacy_deaths or (layer_mort + broiler_mort),
                "eggs_collected": _num(raw.get("eggs_collected"), int),
                "hours_worked": legacy_hours or (broiler_labor + layer_labor + eggwash),
                "broiler_labor_hours": broiler_labor,
                "layer_labor_hours": layer_labor,
                "egg_wash_pack_hours": eggwash,
                "shelter1_moved": _bool(raw.get("shelter1_moved")),
                "shelter2_moved": _bool(raw.get("shelter2_moved")),
                "version": _version(raw),
                "updated_at": (raw.get("updated_at") or "").strip(),
            }
            old = by_id.get(rid)
            if old is None or (record["version"], record["updated_at"]) > (
                old["version"], old["updated_at"]
            ):
                by_id[rid] = record
    return sorted(by_id.values(), key=lambda r: (r["work_date"], r["record_id"]))


def compute(records, media=None, posts=None, supabase_url=None, supabase_key=None):
    media = media or []
    posts = posts or []
    # Index media by work_date and posts by work_date.
    clips_by_date = {}
    for m in media:
        d = str(m.get('work_date', ''))[:10]
        if not d:
            continue
        clips_by_date.setdefault(d, []).append(m)
    posts_by_date = {}
    for p in posts:
        d = str(p.get('work_date', ''))[:10]
        if not d:
            continue
        posts_by_date.setdefault(d, []).append(p)
    by_date = {}
    for r in records:
        day = by_date.setdefault(r["work_date"], {
            "date": r["work_date"], "feed_lbs": 0.0,
            "broiler_feed_lbs": 0.0, "layer_feed_lbs": 0.0,
            "chicks_died": 0, "layer_mortality_count": 0,
            "broiler_mortality_count": 0,
            "eggs_collected": 0, "hours_worked": 0.0,
            "broiler_labor_hours": 0.0, "layer_labor_hours": 0.0,
            "egg_wash_pack_hours": 0.0,
            "shelter1_moved": 0, "shelter2_moved": 0, "reporters": set(),
        })
        day["broiler_feed_lbs"] += r["broiler_feed_lbs"]
        day["layer_feed_lbs"] += r["layer_feed_lbs"]
        day["feed_lbs"] = day["broiler_feed_lbs"] + day["layer_feed_lbs"]
        day["broiler_labor_hours"] += r["broiler_labor_hours"]
        day["layer_labor_hours"] += r["layer_labor_hours"]
        day["egg_wash_pack_hours"] += r["egg_wash_pack_hours"]
        day["layer_mortality_count"] += r["layer_mortality_count"]
        day["broiler_mortality_count"] += r["broiler_mortality_count"]
        day["chicks_died"] = day["layer_mortality_count"] + day["broiler_mortality_count"]
        day["eggs_collected"] += r["eggs_collected"]
        day["hours_worked"] += r["hours_worked"]
        day["shelter1_moved"] += int(r["shelter1_moved"])
        day["shelter2_moved"] += int(r["shelter2_moved"])
        day["reporters"].add(r["employee_code"])

    daily = []
    for day in sorted(by_date.values(), key=lambda d: d["date"], reverse=True):
        dozen = day["eggs_collected"] / 12.0
        date = day["date"]
        day_clips = clips_by_date.get(date, [])
        # Collect posted platforms + thumbnail.
        platforms = []
        thumbnail_path = ''
        posted_at = ''
        for p in posts_by_date.get(date, []):
            if p.get('external_url'):
                platforms.append({'platform': p.get('platform'), 'url': p.get('external_url')})
            if p.get('thumbnail_path') and not thumbnail_path:
                thumbnail_path = p.get('thumbnail_path')
            if p.get('posted_at') and not posted_at:
                posted_at = p.get('posted_at')
        video_url = platforms[0]['url'] if platforms else ''
        thumbnail_url = ''
        if thumbnail_path and supabase_url and supabase_key:
            try:
                thumbnail_url = _signed_storage_url(supabase_url, supabase_key, 'rbf-production-final', thumbnail_path)
            except Exception:
                thumbnail_url = ''
        daily.append({
            "date": day["date"],
            "clip_count": len(day_clips),
            "video_url": video_url,
            "video_platforms": platforms,
            "thumbnail_url": thumbnail_url,
            "posted_at": posted_at,
            "feed_lbs": round(day["feed_lbs"], 2),
            "broiler_feed_lbs": round(day["broiler_feed_lbs"], 2),
            "layer_feed_lbs": round(day["layer_feed_lbs"], 2),
            "chicks_died": day["chicks_died"],
            "layer_mortality_count": day["layer_mortality_count"],
            "broiler_mortality_count": day["broiler_mortality_count"],
            "eggs_collected": day["eggs_collected"],
            "hours_worked": round(day["hours_worked"], 2),
            "broiler_labor_hours": round(day["broiler_labor_hours"], 2),
            "layer_labor_hours": round(day["layer_labor_hours"], 2),
            "egg_wash_pack_hours": round(day["egg_wash_pack_hours"], 2),
            "shelter1_moved": day["shelter1_moved"] > 0,
            "shelter2_moved": day["shelter2_moved"] > 0,
            "feed_lbs_per_dozen": round(day["feed_lbs"] / dozen, 3) if dozen else 0.0,
            "hours_per_dozen": round(day["hours_worked"] / dozen, 3) if dozen else 0.0,
            "reporters": len([x for x in day["reporters"] if x]),
        })

    n = len(daily)
    days_with_video = sum(1 for d in daily if d.get("clip_count", 0) > 0)
    posts_this_month = sum(1 for d in daily if d.get("video_platforms"))
    total_feed = sum(d["feed_lbs"] for d in daily)
    total_broiler_feed_used = sum(d["broiler_feed_lbs"] for d in daily)
    total_layer_feed_used = sum(d["layer_feed_lbs"] for d in daily)
    broiler_feed_in_stock = BROILER_FEED_STOCK_LBS - total_broiler_feed_used
    layer_feed_in_stock = LAYER_FEED_STOCK_LBS - total_layer_feed_used
    total_broiler_labor = sum(d["broiler_labor_hours"] for d in daily)
    total_layer_labor = sum(d["layer_labor_hours"] for d in daily)
    total_eggwash = sum(d["egg_wash_pack_hours"] for d in daily)
    total_deaths = sum(d["chicks_died"] for d in daily)
    layer_mortality = sum(d["layer_mortality_count"] for d in daily)
    broiler_mortality = sum(d["broiler_mortality_count"] for d in daily)
    total_eggs = sum(d["eggs_collected"] for d in daily)
    total_hours = sum(d["hours_worked"] for d in daily)
    shelter1_moves = sum(d["shelter1_moved"] for d in daily)
    shelter2_moves = sum(d["shelter2_moved"] for d in daily)
    last7 = daily[:7]
    broiler_avg_7d = sum(d["broiler_feed_lbs"] for d in last7) / len(last7) if last7 else 0.0
    layer_avg_7d = sum(d["layer_feed_lbs"] for d in last7) / len(last7) if last7 else 0.0
    eggs_avg_7d = sum(d["eggs_collected"] for d in last7) / len(last7) if last7 else 0.0
    hours_avg_7d = sum(d["hours_worked"] for d in last7) / len(last7) if last7 else 0.0
    # Layer cash: egg revenue at $3.75/dozen minus labor ($20/hr) and layer feed ($0.18/lb).
    avg_layer_cash = (eggs_avg_7d / 12.0) * 3.75 - (hours_avg_7d * 20.0 + layer_avg_7d * 0.18)
    total_dozen = total_eggs / 12.0
    stats = {
        "days_reported": n,
        "days_with_video": days_with_video,
        "posts_this_month": posts_this_month,
        "first_date": daily[-1]["date"] if daily else "",
        "last_date": daily[0]["date"] if daily else "",
        "feed_lbs_total": round(total_feed, 2),
        "broiler_feed_used_total": round(total_broiler_feed_used, 2),
        "layer_feed_used_total": round(total_layer_feed_used, 2),
        "broiler_feed_in_stock": round(broiler_feed_in_stock, 2),
        "layer_feed_in_stock": round(layer_feed_in_stock, 2),
        "broiler_feed_avg_7d": round(broiler_avg_7d, 2),
        "layer_feed_avg_7d": round(layer_avg_7d, 2),
        "eggs_avg_7d": round(eggs_avg_7d, 1),
        "hours_avg_7d": round(hours_avg_7d, 2),
        "avg_layer_cash_per_day": round(avg_layer_cash, 2),
        "chicks_died_total": total_deaths,
        "layer_mortality_total": layer_mortality,
        "broiler_mortality_total": broiler_mortality,
        "eggs_collected_total": total_eggs,
        "hours_worked_total": round(total_hours, 2),
        "broiler_labor_hours_total": round(total_broiler_labor, 2),
        "layer_labor_hours_total": round(total_layer_labor, 2),
        "egg_wash_pack_hours_total": round(total_eggwash, 2),
        "shelter1_moves": shelter1_moves,
        "shelter2_moves": shelter2_moves,
        "feed_lbs_avg": round(total_feed / n, 2) if n else 0.0,
        "eggs_avg": round(total_eggs / n, 1) if n else 0,
        "hours_avg": round(total_hours / n, 2) if n else 0.0,
        "feed_lbs_per_dozen": round(total_feed / total_dozen, 3) if total_dozen else 0.0,
        "hours_per_dozen": round(total_hours / total_dozen, 3) if total_dozen else 0.0,
        "eggs_per_hour": round(total_eggs / total_hours, 1) if total_hours else 0.0,
        "last_submission_at": max([r["updated_at"] for r in records] or [""]),
        "contributors": len({r["employee_code"] for r in records if r["employee_code"]}),
    }
    return stats, daily


def render(stats, daily):
    if not daily:
        return (
            '<section class="production" id="daily-production">\n'
            '  <h2>Daily Production — Rogue Branch Farm</h2>\n'
            '  <div class="prod-sub">Employee-reported feed, mortality, eggs and labor.</div>\n'
            '  <div class="prod-empty">No production submissions yet. Entries appear here '
            'automatically once employees start reporting.</div>\n'
            '</section>'
        )

    def card(label, value, hint="", value_class=""):
        hint_html = '<div class="hint">%s</div>' % html_mod.escape(hint) if hint else ""
        cls = ' class="value %s"' % value_class if value_class else ' class="value"'
        return ('<div class="prod-card"><div class="label">%s</div>'
                '<div%s>%s</div>%s</div>') % (
                    html_mod.escape(label), cls, value, hint_html)

    cash = stats["avg_layer_cash_per_day"]
    cash_text = ("-$%s" % format(abs(cash), ",.2f")) if cash < 0 else ("$%s" % format(cash, ",.2f"))
    cards = [
        card("Days Reported", str(stats["days_reported"]),
             "%s to %s" % (stats["first_date"], stats["last_date"])),
        card("Broiler Feed (Avg)", "%s lbs" % format(stats["broiler_feed_avg_7d"], ",.2f"),
             "last 7 reported days"),
        card("Layer Feed (Avg)", "%s lbs" % format(stats["layer_feed_avg_7d"], ",.2f"),
             "last 7 reported days"),
        card("Broiler Feed (lbs)", "%s lbs" % format(stats["broiler_feed_in_stock"], ",.2f"),
             "in stock · %s lbs used" % format(stats["broiler_feed_used_total"], ",.2f")),
        card("Layer Feed (lbs)", "%s lbs" % format(stats["layer_feed_in_stock"], ",.2f"),
             "in stock · %s lbs used" % format(stats["layer_feed_used_total"], ",.2f")),
        card("Layer Mortality Count", format(stats["layer_mortality_total"], ","),
             "total reported"),
        card("Broiler Mortality Count", format(stats["broiler_mortality_total"], ","),
             "total reported"),
        card("Eggs Collected (Avg)", format(stats["eggs_avg_7d"], ",.1f"),
             "last 7 reported days"),
        card("Avg Hours Worked", format(stats["hours_avg_7d"], ",.2f"),
             "last 7 reported days"),
        card("Avg Layer Cash Per Day", cash_text,
             "7-day avg · eggs revenue − labor − layer feed",
             "red" if cash < 0 else "blue"),
         card("Days with Video", str(stats.get("days_with_video", 0)),
              "days reporting clips"),
         card("Days Posted", str(stats.get("posts_this_month", 0)),
              "days with a posted daily video"),
    ]

    rows = []
    for d in daily[:14]:
        moved = []
        if d["shelter1_moved"]:
            moved.append("1")
        if d["shelter2_moved"]:
            moved.append("2")
        shelter_label = "+".join(moved) if moved else "—"
        rows.append(
            "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                html_mod.escape(d["date"]),
                format(d["broiler_feed_lbs"], ",.2f"),
                format(d["layer_feed_lbs"], ",.2f"),
                format(d["layer_mortality_count"], ","),
                format(d["broiler_mortality_count"], ","),
                format(d["eggs_collected"], ","),
                format(d["broiler_labor_hours"], ",.2f"),
                format(d["layer_labor_hours"], ",.2f"),
                format(d["egg_wash_pack_hours"], ",.2f"),
                html_mod.escape(shelter_label),
                (str(d.get("clip_count", 0)) +
                 (' · <img src="' + html_mod.escape(d.get("thumbnail_url", "")) + '" alt="thumb" style="height:28px;vertical-align:middle;border-radius:3px;margin-right:4px">' if d.get("thumbnail_url") else '') +
                 ''.join(' · <a href="' + html_mod.escape(p.get('url', '')) + '" target="_blank" rel="noopener">' + html_mod.escape(p.get('platform', '')) + '</a>' for p in (d.get("video_platforms") or [])) +
                 (' · ' + html_mod.escape(str(d.get("posted_at", ""))[:10]) if d.get("posted_at") else '')),
            )
        )

    updated = html_mod.escape(stats["last_submission_at"].replace("T", " ")[:19])
    return "\n".join([
        '<section class="production" id="daily-production">',
        '  <h2>Daily Production — Rogue Branch Farm</h2>',
        '  <div class="prod-sub">Employee-reported production data '
        '(separate from the financial figures above). '
        '%d days from %d reporter(s)%s.</div>' % (
            stats["days_reported"], stats["contributors"],
            "; last submission " + updated if updated else ""),
        '  <div class="prod-kpis">',
        '\n'.join('    ' + c for c in cards),
        '  </div>',
        '  <table class="prod-table">',
        '    <thead><tr><th>Date</th><th>Broiler (lbs)</th><th>Layer (lbs)</th>'
        '<th>Layer Mort</th><th>Broiler Mort</th>'
        '<th>Eggs</th><th>B.Labor</th><th>L.Labor</th><th>Wash/Pack</th><th>Shelters</th><th>Clips</th></tr></thead>',
        '    <tbody>',
        '\n'.join('      ' + r for r in rows),
        '    </tbody>',
        '  </table>',
        '  <div class="prod-note">Showing the 14 most recent reporting days. '
        'Every submission and edit is audit-logged server-side.</div>',
        '</section>',
    ])


def build(csv_path=None, supabase_url=None, supabase_key=None):
    """Return {'html': ..., 'json': ...} for the RBF dashboard.

    If supabase_url and supabase_key are provided, fetches directly from
    Supabase (Option 3: no CSV intermediate). Otherwise reads from csv_path.
    """
    records = read_records(csv_path, supabase_url=supabase_url, supabase_key=supabase_key)
    media = None
    posts = None
    if supabase_url and supabase_key:
        try:
            media = fetch_media_from_supabase(supabase_url, supabase_key)
        except Exception:
            media = []
        try:
            posts = fetch_posts_from_supabase(supabase_url, supabase_key)
        except Exception:
            posts = []
    stats, daily = compute(records, media=media, posts=posts, supabase_url=supabase_url, supabase_key=supabase_key)
    return {
        "html": render(stats, daily),
        "json": {
            "stats": stats,
            "daily": daily,
            "source": "employee daily production submissions (Supabase)",
        },
    }

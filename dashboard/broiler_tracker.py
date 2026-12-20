"""Broiler Tracker section for the Rogue Branch Farm dashboard.

Tracks up to 9 broiler flocks for 2027. Each flock records:
  - flock: flock number (1..9)
  - start_date: ISO date the flock was placed
  - age_days: current age in days
  - cumulative_feed_lbs: total feed consumed to date
  - mortality_count: chickens dead to date
  - avg_finished_weight: average finished weight (reported at end of cycle)
  - status: not started / active / completed
  - last_updated: ISO timestamp of last PWA report

Data source: bank_statements/broiler_flocks.json (array of flock objects).
If the PWA/bridge writes daily deltas instead, aggregate into this JSON first.

Imported by gen_dashboard.py in the dashboard framework repo. RBF only.
"""
import json, os, html as html_mod
from datetime import date, datetime

BROILER_CSS = """
.broiler{margin:0 32px 32px;background:#fff;border:1px solid #e4e9f0;border-radius:12px;padding:16px 18px}
.broiler h2{margin:0 0 2px;font-size:15px}
.broiler .broiler-sub{color:#6b7787;font-size:12px;margin:0 0 12px}
.broiler-table{border-collapse:collapse;width:100%;font-size:12.5px;font-variant-numeric:tabular-nums}
.broiler-table th,.broiler-table td{text-align:right;padding:6px 10px;border-bottom:1px solid #edf0f4}
.broiler-table th{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:#6b7787}
.broiler-table th:first-child,.broiler-table td:first-child{text-align:left}
.broiler-table tr:last-child td{border-bottom:0}
.broiler-empty{color:#94a3b8;font-style:italic;font-size:12px;padding:6px 0}
.broiler-note{color:#6b7787;font-size:11px;margin-top:10px}
@media(max-width:900px){.broiler{margin:0 16px 24px}}
"""


def _num(v):
    try:
        return float(str(v).strip().replace(',', ''))
    except (TypeError, ValueError):
        return 0.0


def read_flocks(json_path):
    if not os.path.exists(json_path):
        return []
    try:
        with open(json_path) as f:
            d = json.load(f)
        return d.get('flocks', d if isinstance(d, list) else [])
    except Exception:
        return []


def _age_days(flock):
    sd = flock.get('start_date')
    if not sd:
        return flock.get('age_days', 0)
    try:
        start = datetime.fromisoformat(str(sd)[:10]).date()
        return (date.today() - start).days
    except Exception:
        return flock.get('age_days', 0)


def render(flocks):
    if not flocks:
        return (
            '<section class="broiler" id="broiler-tracker">\n'
            '  <h2>Broiler Tracker — 2027 Flocks</h2>\n'
            '  <div class="broiler-sub">Per-flock tracking: age, cumulative feed, mortality, finished weight.</div>\n'
            '  <div class="broiler-empty">No flock data yet. Add entries to broiler_flocks.json or report via the PWA.</div>\n'
            '</section>'
        )
    rows = []
    for f in flocks:
        flock = f.get('flock', '')
        age = _age_days(f)
        feed = _num(f.get('cumulative_feed_lbs'))
        mort = int(_num(f.get('mortality_count')))
        weight = f.get('avg_finished_weight')
        weight_str = '' if weight is None else '%.2f lb' % _num(weight)
        status = f.get('status', '')
        rows.append(
            "<tr><td>Flock %s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                html_mod.escape(str(flock)),
                format(age, ','),
                format(feed, ',.1f'),
                format(mort, ','),
                html_mod.escape(weight_str or '—'),
                html_mod.escape(str(status)),
            )
        )
    return "\n".join([
        '<section class="broiler" id="broiler-tracker">',
        '  <h2>Broiler Tracker — 2027 Flocks</h2>',
        '  <div class="broiler-sub">Per-flock tracking (age, cumulative feed, mortality, finished weight). Updated from PWA daily reports.</div>',
        '  <table class="broiler-table">',
        '    <thead><tr><th>Flock</th><th>Age (days)</th><th>Cumulative Feed (lbs)</th><th>Mortality</th><th>Avg Finished Weight</th><th>Status</th></tr></thead>',
        '    <tbody>',
        '\n'.join('      ' + r for r in rows),
        '    </tbody>',
        '  </table>',
        '  <div class="broiler-note">Showing %d flock(s). Daily reports from the PWA append feed and mortality; finished weight is reported at processing.</div>' % len(flocks),
        '</section>',
    ])


def build(json_path):
    flocks = read_flocks(json_path)
    return {
        'html': render(flocks),
        'json': {'flocks': flocks, 'source': 'broiler_flocks.json (PWA daily reports)'},
    }

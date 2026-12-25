"""Build the static website and the public data downloads into ./site.

    python -m andolan build                  # uses today's date to decide Active / Quiet
    python -m andolan build --today 2026-10-25 --out /tmp/site

The site is one page (index.html) that renders every view from the dataset embedded in it, plus a permanent
page per movement (m/<id>.html) that opens that movement in the app, or lists its reports when JavaScript is off.
The page carries each movement's newest reports; a movement's full file (data/m/<id>.json) loads when it is opened,
so the page does not grow with the archive. Also built: a page for each week (week/<yyyy>-W<ww>.html), feeds for the
whole site and for each movement, and the public data downloads.
It needs no server, so it can be hosted anywhere (GitHub Pages, Netlify, S3).
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import shutil
from datetime import date, timedelta
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from .coverage import coverage, source_key
from .common import (ACTIVE_DAYS, CONFIG, DATA, ROOT, load_briefs, load_inbox, load_movements, load_regions, load_reports,
                     month_or_day, normalize_url, read_json, status_for, today_ist, write_json)

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
STATUS_ORDER = {"active": 0, "quiet": 1, "ended": 2}
WAITING_DAYS = 14   # how long a collected story stays on the public "Waiting for review" list
REPORTS_EMBED = 4   # newest reports of each movement carried in the page; the rest load when the movement is opened
COVERAGE_EMBED_DAYS = 15   # plus every report from the last 15 days, so an older page can work out the lead again
BRIEFS_EMBED_DAYS = 30     # one-off protests on the home page; the full list loads on demand
CLIENT_REPORT_KEYS = ["id", "date", "outlet", "kind", "url", "summary", "read"]
STATUS_LABEL = {"active": "Active", "quiet": "Quiet", "ended": "Ended"}
FONTS = ("https://fonts.googleapis.com/css2?family=Big+Shoulders+Display:wght@700;800;900"
         "&family=Big+Shoulders+Text:wght@500;600;700&family=Mukta:wght@400;500;600;700&display=swap")

e = html.escape


def fmt(s: str | None) -> str:
    if not s:
        return ""
    y, m, d = month_or_day(s)
    return f"{d} {MONTHS[m - 1]} {y}" if d else f"{MONTHS[m - 1]} {y}"


def load_site_config() -> dict:
    cfg = {"title": "Andolan Index", "tagline": "", "base_url": "", "repo_url": "", "active_days": ACTIVE_DAYS,
           "waiting_days": WAITING_DAYS}
    cfg.update(read_json(CONFIG / "site.json"))
    cfg["base_url"] = (os.environ.get("ANDOLAN_BASE_URL") or cfg["base_url"]).rstrip("/")
    return cfg


def assemble(data: Path, today: date, active_days: int) -> list[dict]:
    """Movements with their reports attached and Active / Quiet / Ended worked out."""
    movements = load_movements(data)
    by_movement: dict[str, list[dict]] = {mid: [] for mid in movements}
    for r in load_reports(data):
        if r["movement"] in by_movement:
            by_movement[r["movement"]].append(r)
    out = []
    for mid, m in movements.items():
        reps = sorted(by_movement[mid], key=lambda r: (r["date"], r["id"]), reverse=True)
        latest = date.fromisoformat(reps[0]["date"]) if reps else None
        outlets = sorted({r["outlet"] for r in reps})
        out.append({**m, "status": status_for(m, latest, today, active_days), "latest_report": reps[0]["date"] if reps else None,
                    "first_report": reps[-1]["date"] if reps else None, "report_count": len(reps),
                    "outlet_count": len({source_key(o) for o in outlets}), "outlets": outlets, "reports": reps})
    out.sort(key=lambda m: (STATUS_ORDER[m["status"]], [-ord(c) for c in (m["latest_report"] or "")]))
    return out


# ---------- HTML ----------

def embed_json(obj) -> str:
    """JSON that is safe inside <script type="application/json">: no '<', '>' or '&' can close the tag."""
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))


def waiting_for_review(data: Path, movements: list[dict], today: date | None = None, days: int = WAITING_DAYS) -> list[dict]:
    """Headlines and links of inbox stories, for the 'Waiting for review' strip. Only used when autonomy is 'links'.
    AI-written text is deliberately left out: nothing the model wrote is shown until an editor approves it.
    Only stories that are dated, from the last `days` days and not already published: an old or undated headline on
    the front page reads as news when it is not, and a published one would appear twice."""
    from .ai import load_config
    if load_config().get("autonomy") != "links":
        return []
    today = today or today_ist()
    cutoff = (today - timedelta(days=days)).isoformat()
    published = {normalize_url(r["url"]) for m in movements for r in m.get("reports", [])}
    known = {m["id"] for m in movements}
    out = []
    for c in load_inbox(data):
        if not c.get("published") or c["published"] < cutoff or normalize_url(c["url"]) in published:
            continue
        ai = c.get("ai") or {}
        if ai and (not ai.get("is_protest_in_india") or ai.get("movement") == "none"):
            continue
        guess = ai.get("movement") if ai.get("movement") in known else c.get("suggested_movement")
        out.append({"title": c["title"], "outlet": c["outlet"], "url": c["url"], "published": c.get("published"),
                    "movement": guess if guess in known else None, "importance": ai.get("importance")})
    out.sort(key=lambda x: (x["importance"] or 0, x["published"] or ""), reverse=True)
    return out[:8]


def client_movement(m: dict, today: date) -> dict:
    """What the page carries for one movement: everything for the map, the lists and the home page, the newest
    reports and every report of the last COVERAGE_EMBED_DAYS days. The full file loads when the movement is opened."""
    keep = ["id", "name", "short_name", "aliases", "cause", "states", "places", "locations", "started", "ended", "about",
            "demands", "organisers", "outcome", "related", "status", "latest_report", "first_report", "report_count",
            "outlet_count", "outlets"]
    out = {k: m[k] for k in keep if k in m}
    cut = (today - timedelta(days=COVERAGE_EMBED_DAYS)).isoformat()
    out["reports"] = [{k: r[k] for k in CLIENT_REPORT_KEYS if k in r}
                      for i, r in enumerate(m["reports"]) if i < REPORTS_EMBED or r["date"] >= cut]
    if m.get("context"):
        c = m["context"]
        out["context"] = {"question": c["question"], "short": c["short"], "impact": c["impact"][:2]}
    # every day with a report, and its outlets, for the dots on the timelines
    days: dict[str, list[str]] = {}
    for r in m["reports"]:
        days.setdefault(r["date"], []).append(r["outlet"])
    out["days"] = [[d, o] for d, o in days.items()]
    return out


def client_brief(b: dict) -> dict:
    s = b["sources"][0]
    out = {"id": b["id"], "date": b["date"], "headline": b["headline"], "place": b["place"], "states": b["states"],
           "cause": b["cause"], "outlet": s["outlet"], "url": s["url"], "n": len(b["sources"])}
    if b.get("movement"):
        out["movement"] = b["movement"]
    return out


def week_label(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def client_data(cfg: dict, movements: list[dict], directory: list[dict], today: date, waiting: list[dict] | None = None,
                briefs: list[dict] | None = None) -> dict:
    briefs = briefs or []
    # the lead is worked out from every report; each movement's coverage numbers go to the page with it
    full = [{k: m[k] for k in ("id", "status", "reports", "report_count") if k in m} for m in movements]
    lead = coverage(full, today)
    client = [client_movement(m, today) for m in movements]
    for c, f in zip(client, full):
        c["coverage"] = f["coverage"]
    cut = (today - timedelta(days=BRIEFS_EMBED_DAYS)).isoformat()
    newest = max([m["latest_report"] for m in movements if m.get("latest_report")] + [b["date"] for b in briefs] or [today.isoformat()])
    return {
        "today": today.isoformat(),
        "config": {k: cfg[k] for k in ("title", "tagline", "base_url", "repo_url", "active_days", "waiting_days")},
        "movements": client,
        "lead": lead,
        "briefs": [client_brief(b) for b in briefs if b["date"] >= cut],
        "briefs_total": len(briefs),
        "week": week_label(date.fromisoformat(newest)),
        "regions": [{"id": r["id"], "name": r["name"], "states": r["states"]} for r in load_regions()],
        "directory": directory,
        "map": read_json(ROOT / "site_src" / "india-map.json"),
        "waiting": waiting or [],
        "ai": _ai_public(),
    }


def _ai_public() -> dict:
    from .ai import load_config
    c = load_config()
    model = c["ollama"]["model"] if c["provider"] == "ollama" else c["anthropic"]["model"] if c["provider"] == "anthropic" else None
    return {"provider": c["provider"], "model": model, "autonomy": c["autonomy"]}


def noscript_list(movements: list[dict], root: str) -> str:
    items = "".join(f'<li><a href="{root}m/{m["id"]}.html">{e(m["name"])}</a>: {STATUS_LABEL[m["status"]].lower()}, '
                    f'{m["report_count"]} report{"s" if m["report_count"] != 1 else ""}.</li>' for m in movements)
    return f'<div style="max-width:70ch;margin:2rem auto;padding:0 16px;font-family:system-ui,sans-serif"><h1>Andolan Index</h1><ul>{items}</ul></div>'


SHARE = ROOT / "site_src" / "share"   # link-preview images (made by `python -m andolan share`), copied to share/


def share_image(name: str) -> str | None:
    """The preview image for a page: its own if one was made, else the site's."""
    for n in (name, "site"):
        if n and (SHARE / f"{n}.png").exists():
            return f"share/{n}.png"
    return None


def head_extra(cfg: dict, path: str, title: str, desc: str, image: str | None = None) -> str:
    base = cfg["base_url"]
    if not base:
        return ""
    url = f"{base}/{path}"
    img = share_image(image or "")
    pic = (f'<meta property="og:image" content="{e(base)}/{img}"><meta property="og:image:width" content="1200">'
           f'<meta property="og:image:height" content="630"><meta name="twitter:card" content="summary_large_image">') if img else ""
    return (f'<link rel="canonical" href="{e(url)}"><meta property="og:title" content="{e(title)}">'
            f'<meta property="og:description" content="{e(desc)}"><meta property="og:type" content="website"><meta property="og:url" content="{e(url)}">'
            f'<meta property="og:site_name" content="{e(cfg["title"])}">{pic}')


def render_index(cfg: dict, movements: list[dict], directory: list[dict], today: date, waiting: list[dict] | None = None,
                 briefs: list[dict] | None = None) -> str:
    template = (ROOT / "site_src" / "index.html").read_text(encoding="utf-8")
    fill = {
        "title": e(cfg["title"]), "description": e(cfg["tagline"]), "root": "", "fonts": e(FONTS),
        "head_extra": head_extra(cfg, "", cfg["title"], cfg["tagline"], "site"),
        "noscript": noscript_list(movements, ""),
        "data": embed_json(client_data(cfg, movements, directory, today, waiting, briefs)),
    }
    for k, v in fill.items():
        template = template.replace("{{" + k + "}}", v)
    return template


def permalink_page(cfg: dict, m: dict) -> str:
    """A stable URL for each movement. With JavaScript it opens the movement inside the app; without, it lists the reports."""
    reps = "".join(f'<li><b>{fmt(r["date"])}</b>, <a href="{e(r["url"])}">{e(r["outlet"])}</a>{"" if r["read"] else " (headline only)"}: {e(r["summary"])}</li>'
                   for r in m["reports"])
    title = f'{m["name"]} | {cfg["title"]}'
    dates = f'Began {fmt(m["started"])}' + (f', ended {fmt(m["ended"])}' if m.get("ended") else "")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)}</title><meta name="description" content="{e(m["about"][:200])}">{head_extra(cfg, f'm/{m["id"]}.html', title, m["about"][:200], m["id"])}
<link rel="alternate" type="application/atom+xml" title="New reports: {e(m.get("short_name") or m["name"])}" href="{m["id"]}.xml">
<script>location.replace("../index.html#{m["id"]}");</script></head>
<body style="max-width:70ch;margin:2rem auto;padding:0 16px;font-family:system-ui,sans-serif;line-height:1.5">
<p><a href="../index.html">Andolan Index</a></p><h1>{e(m["name"])}</h1>
<p>{STATUS_LABEL[m["status"]]}. {e(m["places"])}. {dates}.</p><p>{e(m["about"])}</p><p><b>Demands:</b> {e(m["demands"])}</p>
<h2>Reports</h2><ul>{reps}</ul>{background_html(m)}</body></html>"""


def background_html(m: dict) -> str:
    c = m.get("context")
    if not c:
        return ""
    paras = "".join(f"<p>{e(x)}</p>" for x in c["explainer"])
    impact = "".join(f"<li>{e(x)}</li>" for x in c["impact"])
    srcs = "".join(f'<li><a href="{e(x["url"])}">{e(x["title"])}</a></li>' for x in c["sources"])
    return (f'<h2>Background: {e(c["question"])}</h2><p>{e(c["short"])}</p>{paras}'
            f'<h3>What it changes</h3><ul>{impact}</ul><h3>Sources</h3><ol>{srcs}</ol>')


def about_redirect() -> str:
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>How this works | Andolan Index</title>'
            '<script>location.replace("index.html#about");</script></head><body><p><a href="index.html#about">How this works</a></p></body></html>')


def _entry(eid: str, title: str, link: str, day: str, summary: str, category: str) -> str:
    return (f'<entry><id>tag:andolan-index,{day}:{xml_escape(eid)}</id><title>{xml_escape(title)}</title>'
            f'<link href="{xml_escape(link)}"/><updated>{day}T00:00:00Z</updated><category term="{xml_escape(category)}"/>'
            f'<summary>{xml_escape(summary)}</summary></entry>')


def _feed(cfg: dict, fid: str, title: str, path: str, page: str, entries: list[tuple[str, str]], today: date) -> str:
    """entries: (date, <entry> xml), newest first."""
    base = cfg["base_url"]
    links = f'<link rel="self" href="{xml_escape(base)}/{path}"/><link href="{xml_escape(base)}/{page}"/>' if base else ""
    updated = (entries[0][0] if entries else today.isoformat()) + "T00:00:00Z"
    return (f'<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom"><id>tag:andolan-index,2026:{fid}</id>'
            f'<title>{xml_escape(title)}</title><updated>{updated}</updated>{links}{"".join(x for _, x in entries)}</feed>')


def _report_entry(r: dict, name: str) -> tuple[str, str]:
    return r["date"], _entry(r["id"], f"{name}: {r['outlet']}", r["url"], r["date"], r["summary"], name)


def _brief_entry(b: dict) -> tuple[str, str]:
    s = b["sources"][0]
    return b["date"], _entry(b["id"], f"Other protest, {b['place']}: {s['outlet']}", s["url"], b["date"], b["headline"], "Other protests")


def atom_feed(cfg: dict, movements: list[dict], today: date, briefs: list[dict] | None = None) -> str:
    """New reports on every movement, and one-off protests."""
    names = {m["id"]: m["name"] for m in movements}
    entries = [_report_entry(r, names[r["movement"]]) for m in movements for r in m["reports"]]
    entries += [_brief_entry(b) for b in briefs or []]
    entries.sort(key=lambda x: x[0], reverse=True)
    return _feed(cfg, "feed", f'{cfg["title"]}: newest reports', "feed.xml", "", entries[:60], today)


def movement_feed(cfg: dict, m: dict, today: date) -> str:
    entries = [_report_entry(r, m["name"]) for r in m["reports"][:50]]
    return _feed(cfg, f"m:{m['id']}", f'{m["name"]} | {cfg["title"]}', f'm/{m["id"]}.xml', f'm/{m["id"]}.html', entries, today)


# ---------- the week in protests ----------

def week_bounds(label: str) -> tuple[date, date]:
    y, w = label.split("-W")
    start = date.fromisocalendar(int(y), int(w), 1)
    return start, start + timedelta(days=6)


def fmt_range(a: date, b: date) -> str:
    if a.month == b.month:
        return f"{a.day}–{b.day} {MONTHS[b.month - 1]} {b.year}"
    if a.year == b.year:
        return f"{a.day} {MONTHS[a.month - 1]} – {b.day} {MONTHS[b.month - 1]} {b.year}"
    return f"{a.day} {MONTHS[a.month - 1]} {a.year} – {b.day} {MONTHS[b.month - 1]} {b.year}"


def _page(cfg: dict, path: str, title: str, desc: str, body: str, root: str = "../") -> str:
    """A static page in the site's own style: its stylesheet, fonts, top bar and footer."""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{e(title)}</title><meta name="description" content="{e(desc)}"><meta name="theme-color" content="#0b0d26"><link rel="icon" href="data:,">
{head_extra(cfg, path, title, desc, "site")}
<link rel="alternate" type="application/atom+xml" title="New reports" href="{root}feed.xml">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="{e(FONTS)}"><link rel="stylesheet" href="{root}assets/style.css"></head>
<body><header class="nav gut"><div class="nav-in"><div class="nav-l"><a class="brand" href="{root}index.html">Andolan Index</a></div>
<nav aria-label="Site"><a href="{root}index.html#ledger">Movements</a><a href="{root}index.html#about">How this works</a></nav></div></header>
{body}
<footer class="foot gut"><div class="wrap foot-in"><div class="foot-id"><p class="foot-brand">Andolan Index</p>
<p>Andolan Index is independent and is not affiliated with any party, union, organisation or government. Summaries are written in our own words, and where protesters and authorities disagree, each account is attributed to whoever gave it.</p></div>
<div class="foot-col"><h2>Follow</h2><ul><li><a href="{root}feed.xml">Feed of new reports</a></li><li><a href="{root}week/index.html">Every week</a></li></ul></div>
<p class="foot-note">The data is free to reuse under CC BY 4.0.</p></div></footer></body></html>"""


def week_page(cfg: dict, label: str, movements: list[dict], briefs: list[dict], labels: list[str], today: date) -> str:
    a, b = week_bounds(label)
    lo, hi = a.isoformat(), b.isoformat()
    groups = []
    for m in movements:
        reps = [r for r in m["reports"] if lo <= r["date"] <= hi]
        if reps:
            groups.append((m, reps))
    groups.sort(key=lambda g: (-len(g[1]), g[0]["name"]))
    others = sorted((x for x in briefs if lo <= x["date"] <= hi), key=lambda x: (x["date"], x["id"]), reverse=True)
    n_rep = sum(len(r) for _, r in groups)
    outlets = {source_key(r["outlet"]) for _, reps in groups for r in reps}
    rng = fmt_range(a, b)
    current = a <= today <= b
    title = f'{"This week" if current else "The week"} in protests: {rng}'
    plural = lambda n, w: f"{n} {w}{'' if n == 1 else 's'}"
    lede = (f'{plural(n_rep, "report")} on {plural(len(groups), "movement")} from {plural(len(outlets), "outlet")}'
            + (f', and {plural(len(others), "other protest")}' if others else "") + ".")
    if not groups and not others:
        lede = "Nothing was approved for this week."

    def rep_li(r: dict) -> str:
        return (f'<li class="rep"><time datetime="{r["date"]}">{e(fmt(r["date"])[:-5])}</time><div><p class="rep-src">'
                f'<a class="out" href="{e(r["url"])}" target="_blank" rel="noopener">{e(r["outlet"])}</a><span class="kind">{e(r["kind"])}</span></p>'
                f'<p class="rep-sum">{e(r["summary"])}</p></div></li>')

    secs = "".join(
        f'<section class="wk-mv"><h2><a href="../m/{m["id"]}.html">{e(m["name"])}</a></h2>'
        f'<p class="wk-meta">{STATUS_LABEL[m["status"]]} · {e(m["places"])} · {plural(len(reps), "report")} this week</p>'
        f'<ul class="reps">{"".join(rep_li(r) for r in reps)}</ul></section>' for m, reps in groups)
    if others:
        items = "".join(
            f'<li class="rep"><time datetime="{x["date"]}">{e(fmt(x["date"])[:-5])}</time><div><p class="rep-src"><b>{e(x["place"])}</b>'
            + "".join(f'<a class="out" href="{e(s["url"])}" target="_blank" rel="noopener">{e(s["outlet"])}</a>' for s in x["sources"][:3])
            + f'</p><p class="rep-sum">{e(x["headline"])}</p></div></li>' for x in others)
        secs += f'<section class="wk-mv wk-other"><h2>Other protests</h2><p class="wk-meta">One-off protests that are not part of a movement we track.</p><ul class="reps">{items}</ul></section>'
    i = labels.index(label)
    prev_l = labels[i - 1] if i > 0 else None
    next_l = labels[i + 1] if i + 1 < len(labels) else None
    def wk_link(lbl: str, cls: str, word: str) -> str:
        s, f_ = week_bounds(lbl)
        return f'<a class="{cls}" href="{lbl}.html"><span>{word}</span><strong>{fmt_range(s, f_)}</strong></a>'
    pager = (f'<nav class="pager wrap" aria-label="Other weeks">{wk_link(prev_l, "", "Previous week") if prev_l else "<span></span>"}'
             f'{wk_link(next_l, "next", "Next week") if next_l else "<span></span>"}</nav>')
    body = (f'<main><article class="mview weekview"><div class="gut"><div class="wrap">'
            f'<header class="mhead"><p class="mstatus"><b>The week in protests</b></p><h1>{e(rng)}</h1><p class="aka">{lede} '
            f'<a href="index.html">Every week</a></p></header>{secs}</div></div>'
            f'<div class="pager-sec gut">{pager}</div></article></main>')
    return _page(cfg, f"week/{label}.html", f'{title} | {cfg["title"]}', lede, body)


def week_index(cfg: dict, labels: list[str], counts: dict[str, tuple[int, int]]) -> str:
    rows = "".join(
        f'<li class="rep"><time>{e(lbl)}</time><div><p class="rep-src"><a class="out" href="{lbl}.html">{fmt_range(*week_bounds(lbl))}</a></p>'
        f'<p class="rep-sum">{counts[lbl][0]} report{"s" if counts[lbl][0] != 1 else ""}'
        + (f', {counts[lbl][1]} other protest{"s" if counts[lbl][1] != 1 else ""}' if counts[lbl][1] else "")
        + '</p></div></li>' for lbl in reversed(labels))
    body = (f'<main><article class="mview weekview"><div class="gut"><div class="wrap"><header class="mhead"><p class="mstatus"><b>The week in protests</b></p>'
            f'<h1>Every week</h1><p class="aka">Every report and one-off protest on record, a week at a time, newest first.</p></header>'
            f'<section class="wk-mv"><ul class="reps">{rows}</ul></section></div></div></article></main>')
    return _page(cfg, "week/index.html", f'Every week | {cfg["title"]}', "The week in protests, every week on record.", body)


def search_index(movements: list[dict], briefs: list[dict]) -> dict:
    """Compact text for full search, loaded the first time someone searches."""
    return {"r": [[r["movement"], r["date"], r["outlet"], r["summary"], r["id"]] for m in movements for r in m["reports"]],
            "b": [[b["id"], b["date"], b["headline"], b["place"], b["sources"][0]["url"], b["sources"][0]["outlet"]] for b in briefs]}


def sitemap(cfg: dict, movements: list[dict], weeks: list[str] | None = None) -> str:
    urls = ["", "about.html"] + [f"m/{m['id']}.html" for m in movements] + ["week/index.html"] + [f"week/{w}.html" for w in weeks or []]
    return ('<?xml version="1.0" encoding="utf-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + "".join(f'<url><loc>{xml_escape(cfg["base_url"] + "/" + u)}</loc></url>' for u in urls) + "</urlset>")


def build(*, out: Path, today: date, data: Path = DATA) -> dict:
    cfg = load_site_config()
    movements = assemble(data, today, cfg["active_days"])
    briefs = sorted(load_briefs(data), key=lambda b: (b["date"], b["id"]), reverse=True)
    directory = read_json(data / "directory.json") if (data / "directory.json").exists() else []
    if out.exists():
        shutil.rmtree(out)
    (out / "assets").mkdir(parents=True)
    for name in ("style.css", "app.js"):
        shutil.copy(ROOT / "site_src" / name, out / "assets" / name)
    if SHARE.exists():
        shutil.copytree(SHARE, out / "share")
    waiting = waiting_for_review(data, movements, today, cfg.get("waiting_days", WAITING_DAYS))
    (out / "index.html").write_text(render_index(cfg, movements, directory, today, waiting, briefs), encoding="utf-8")
    (out / "about.html").write_text(about_redirect(), encoding="utf-8")
    (out / "m").mkdir()
    for m in movements:
        (out / "m" / f'{m["id"]}.html').write_text(permalink_page(cfg, m), encoding="utf-8")
        (out / "m" / f'{m["id"]}.xml').write_text(movement_feed(cfg, m, today), encoding="utf-8")
        write_json(out / "data" / "m" / f'{m["id"]}.json', m)
    write_json(out / "data" / "movements.json", movements)
    names = {m["id"]: m["name"] for m in movements}
    flat = [{**r, "movement_name": names[r["movement"]]} for m in movements for r in m["reports"]]
    flat.sort(key=lambda r: (r["date"], r["id"]), reverse=True)
    write_json(out / "data" / "reports.json", flat)
    cols = ["id", "movement", "movement_name", "date", "outlet", "kind", "url", "archive_url", "summary", "read", "added"]
    with (out / "data" / "reports.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(flat)
    write_json(out / "data" / "briefs.json", briefs)
    with (out / "data" / "briefs.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "date", "headline", "place", "states", "cause", "sources", "movement", "added"])
        for b in briefs:
            w.writerow([b["id"], b["date"], b["headline"], b["place"], "; ".join(b["states"]), b["cause"],
                        " ".join(s["url"] for s in b["sources"]), b.get("movement", ""), b["added"]])
    (out / "data" / "search.json").write_text(json.dumps(search_index(movements, briefs), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (out / "feed.xml").write_text(atom_feed(cfg, movements, today, briefs), encoding="utf-8")
    # the week in protests: a page for every week with something on record
    counts: dict[str, list[int]] = {}
    for r in flat:
        counts.setdefault(week_label(date.fromisoformat(r["date"])), [0, 0])[0] += 1
    for b in briefs:
        counts.setdefault(week_label(date.fromisoformat(b["date"])), [0, 0])[1] += 1
    weeks = sorted(counts)
    (out / "week").mkdir()
    for label in weeks:
        (out / "week" / f"{label}.html").write_text(week_page(cfg, label, movements, briefs, weeks, today), encoding="utf-8")
    (out / "week" / "index.html").write_text(week_index(cfg, weeks, {k: tuple(v) for k, v in counts.items()}), encoding="utf-8")
    if cfg["base_url"]:
        (out / "sitemap.xml").write_text(sitemap(cfg, movements, weeks), encoding="utf-8")
        (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {cfg['base_url']}/sitemap.xml\n", encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    return {"movements": len(movements), "reports": len(flat), "briefs": len(briefs), "weeks": len(weeks),
            "active": sum(m["status"] == "active" for m in movements)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="andolan build")
    ap.add_argument("--out", type=Path, default=ROOT / "site")
    ap.add_argument("--today", type=date.fromisoformat, default=None)
    args = ap.parse_args(argv)
    stats = build(out=args.out, today=args.today or today_ist())
    print(f"Built {stats['movements']} movements ({stats['active']} active), {stats['reports']} reports, "
          f"{stats['briefs']} other protests, {stats['weeks']} weeks -> {args.out}")
    return 0

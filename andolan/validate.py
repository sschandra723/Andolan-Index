"""Check every data file against its schema and against the rest of the dataset.

    python -m andolan validate            # exit code 1 if anything is wrong
"""
from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

from jsonschema import Draft202012Validator

from .common import (DATA, SCHEMA, brief_id, load_expired, load_regions, load_rejected, normalize_url, read_json, report_id,
                     today_ist)


def _validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(read_json(SCHEMA / name))


def _schema_errors(validator: Draft202012Validator, obj, label: str) -> list[str]:
    return [f"{label}: {'/'.join(map(str, e.absolute_path)) or '(root)'}: {e.message}" for e in validator.iter_errors(obj)]


def check_dataset(data: Path = DATA, today: date | None = None, warnings: list[str] | None = None) -> list[str]:
    """Returns problems that must be fixed before publishing. Pass a list as `warnings` to also collect things an
    editor should tidy but that do not break the site."""
    today = today or today_ist()
    errors: list[str] = []
    warnings = warnings if warnings is not None else []
    v_move, v_rep, v_cand, v_dir, v_brief = (_validator(n) for n in
        ("movement.schema.json", "report.schema.json", "candidate.schema.json", "directory.schema.json", "brief.schema.json"))

    def load(path: Path):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            errors.append(f"{path.relative_to(data)}: cannot read JSON ({e})")
            return None

    # movements
    movements: dict[str, dict] = {}
    for p in sorted((data / "movements").glob("*.json")):
        m = load(p)
        if m is None:
            continue
        label = f"movements/{p.name}"
        errors += _schema_errors(v_move, m, label)
        if isinstance(m, dict) and m.get("id"):
            if p.stem != m["id"]:
                errors.append(f"{label}: file name must match id '{m['id']}'")
            if m["id"] in movements:
                errors.append(f"{label}: duplicate movement id")
            movements[m["id"]] = m
            if "TODO" in json.dumps(m):
                errors.append(f"{label}: still contains TODO placeholders")
            if m.get("ended") and m.get("started") and m["ended"] < m["started"][:10].ljust(10, "0"):
                errors.append(f"{label}: ended is before started")

    # reports
    seen_pairs: dict[tuple[str, str], str] = {}
    per_movement: dict[str, int] = {mid: 0 for mid in movements}
    latest: dict[str, str] = {}
    for p in sorted((data / "reports").glob("*/*/*.json")):
        r = load(p)
        if r is None:
            continue
        label = f"reports/{p.relative_to(data / 'reports')}"
        errs = _schema_errors(v_rep, r, label)
        errors += errs
        if errs or not isinstance(r, dict):
            continue
        if p.stem != r["id"] or p.parent.parent.name != r["date"][:4] or p.parent.name != r["date"][5:7]:
            errors.append(f"{label}: file name/folder must be reports/<yyyy>/<mm>/{r['id']}.json matching the date")
        if r["id"] != report_id(r["date"], r["outlet"], r["url"], r["movement"]):
            errors.append(f"{label}: id does not match date/outlet/url/movement (expected {report_id(r['date'], r['outlet'], r['url'], r['movement'])})")
        if r["movement"] not in movements:
            errors.append(f"{label}: unknown movement '{r['movement']}'")
        else:
            per_movement[r["movement"]] += 1
            latest[r["movement"]] = max(latest.get(r["movement"], ""), r["date"])
        if date.fromisoformat(r["date"]) > today + timedelta(days=1):
            errors.append(f"{label}: date {r['date']} is in the future")
        key = (r["movement"], normalize_url(r["url"]))
        if key in seen_pairs:
            errors.append(f"{label}: same article already filed under '{r['movement']}' ({seen_pairs[key]})")
        seen_pairs[key] = p.name

    report_ids = {p.stem for p in (data / "reports").glob("*/*/*.json")}
    for mid, m in movements.items():
        label = f"movements/{mid}.json"
        for rel in m.get("related", []):
            if rel == mid:
                errors.append(f"{label}: related lists the movement itself")
            elif rel not in movements:
                errors.append(f"{label}: related movement '{rel}' does not exist")
        dates = [x["date"] for x in m.get("timeline", [])]
        if dates != sorted(dates):
            errors.append(f"{label}: timeline must run oldest first")
        for x in m.get("timeline", []):
            if x.get("report") and x["report"] not in report_ids:
                errors.append(f"{label}: timeline entry {x['date']} points at report '{x['report']}', which does not exist")
        if m.get("outcome") and m["outcome"].get("date") and m.get("started") and m["outcome"]["date"] < m["started"][:10].ljust(10, "0"):
            errors.append(f"{label}: outcome date is before the movement started")

    for mid, n in per_movement.items():
        if n == 0:
            errors.append(f"movements/{mid}.json: no reports yet; every movement needs at least one")
        ended = movements[mid].get("ended")
        if ended and latest.get(mid, "") > ended:
            warnings.append(f"movements/{mid}.json: marked ended on {ended} but has a report from {latest[mid]}; "
                            "remove `ended` if it has started again, or move the report")

    # briefs (one-off protests)
    report_urls = {normalize_url(u) for (_, u) in seen_pairs}
    brief_urls: dict[str, str] = {}
    brief_ids: set[str] = set()
    for p in sorted((data / "briefs").glob("*/*/*.json")):
        b = load(p)
        if b is None:
            continue
        label = f"briefs/{p.relative_to(data / 'briefs')}"
        errs = _schema_errors(v_brief, b, label)
        errors += errs
        if errs or not isinstance(b, dict):
            continue
        if p.stem != b["id"] or p.parent.parent.name != b["date"][:4] or p.parent.name != b["date"][5:7]:
            errors.append(f"{label}: file name/folder must be briefs/<yyyy>/<mm>/{b['id']}.json matching the date")
        expected = brief_id(b["date"], b["place"], b["sources"][0]["url"])
        if b["id"] != expected:
            errors.append(f"{label}: id does not match date/place/first source (expected {expected})")
        brief_ids.add(b["id"])
        if b.get("movement") and b["movement"] not in movements:
            errors.append(f"{label}: unknown movement '{b['movement']}'")
        if date.fromisoformat(b["date"]) > today + timedelta(days=1):
            errors.append(f"{label}: date {b['date']} is in the future")
        for s in b["sources"]:
            key = normalize_url(s["url"])
            if key in brief_urls and brief_urls[key] != b["id"]:
                errors.append(f"{label}: source {s['url']} is already a source of {brief_urls[key]}")
            brief_urls[key] = b["id"]
            if key in report_urls:
                warnings.append(f"{label}: source {s['url']} is also filed as a report under a movement")

    # inbox
    rejected = load_rejected(data)
    expired = load_expired(data)
    for p in sorted((data / "inbox").glob("*.json")):
        c = load(p)
        if c is None:
            continue
        label = f"inbox/{p.name}"
        errs = _schema_errors(v_cand, c, label)
        errors += errs
        if errs or not isinstance(c, dict):
            continue
        if p.stem != c["id"]:
            errors.append(f"{label}: file name must match id")
        if c["suggested_movement"] and c["suggested_movement"] not in movements:
            errors.append(f"{label}: suggested_movement '{c['suggested_movement']}' does not exist")
        ai_mv = (c.get("ai") or {}).get("movement")
        if ai_mv and ai_mv not in movements and ai_mv not in ("new", "none"):
            errors.append(f"{label}: AI movement '{ai_mv}' does not exist")
        if normalize_url(c["url"]) in rejected:
            errors.append(f"{label}: URL is on the rejected list; `python -m andolan curate tidy` removes it")
        if normalize_url(c["url"]) in expired:
            errors.append(f"{label}: URL is on the expired list; `python -m andolan curate tidy` removes it")
        if normalize_url(c["url"]) in brief_urls:
            warnings.append(f"{label}: already published in the list of other protests; `python -m andolan curate tidy` removes it")
        dup = c.get("duplicate_of")
        if dup and not ((data / "inbox" / f"{dup}.json").exists() or dup in report_ids):
            warnings.append(f"{label}: duplicate_of '{dup}' is no longer waiting or published")
        if normalize_url(c["url"]) in report_urls:
            warnings.append(f"{label}: already published as a report; `python -m andolan curate tidy` removes it")
        if not c.get("published"):
            warnings.append(f"{label}: no publication date; open the article and add it, or reject the story")

    # regions: every state in exactly one region
    regions = load_regions()
    if regions:
        state_enum = set(read_json(SCHEMA / "movement.schema.json")["$defs"]["state"]["enum"]) - {"Nationwide"}
        seen_states = [s for g in regions for s in g["states"]]
        for s in sorted(state_enum - set(seen_states)):
            errors.append(f"config/regions.json: '{s}' is in no region")
        for s in sorted(set(seen_states) - state_enum):
            errors.append(f"config/regions.json: '{s}' is not a state or union territory in the schema")
        for s in sorted({s for s in seen_states if seen_states.count(s) > 1}):
            errors.append(f"config/regions.json: '{s}' is in more than one region")

    # directory
    d = data / "directory.json"
    if d.exists():
        obj = load(d)
        if obj is not None:
            errors += _schema_errors(v_dir, obj, "directory.json")
    return errors


def main(argv: list[str] | None = None) -> int:
    warnings: list[str] = []
    errors = check_dataset(warnings=warnings)
    for w in warnings:
        print(f"  note: {w}")
    if errors:
        print(f"{len(errors)} problem(s):", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1
    movements = len(list((DATA / "movements").glob("*.json")))
    reports = len(list((DATA / "reports").glob("*/*/*.json")))
    briefs = len(list((DATA / "briefs").glob("*/*/*.json")))
    inbox = len(list((DATA / "inbox").glob("*.json")))
    print(f"OK: {movements} movements, {reports} reports, {briefs} other protests, {inbox} in inbox")
    return 0

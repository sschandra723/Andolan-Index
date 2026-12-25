"""Turn inbox candidates into reports, or reject them. Also add articles found by hand.

    python -m andolan curate list
    python -m andolan curate promote <id> [--movement <movement-id>] [--summary "..."] [--read] [--kind news]
        (without --summary, uses the AI draft if it passed its checks; without --movement, the AI's or collector's guess)
    python -m andolan curate accept-ai [--min-score 0]     # approve every AI draft that passed its checks
    python -m andolan curate reject <id> [--reason "not about a protest"]
    python -m andolan curate add --url URL --outlet NAME --date YYYY-MM-DD --movement ID --summary "..." [--read]
    python -m andolan curate new-movement <id> [--from <candidate-id>]   # stub to fill in; --from pre-fills the AI's proposal
    python -m andolan curate pending [--since YYYY-MM-DD] [--json]       # the waiting list, compact, for reviewing
    python -m andolan curate apply decisions.json [--check]              # a whole review at once (see docs/approval-run.md)
    python -m andolan curate expire [--days 30]                         # stories waiting too long leave the list
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from jsonschema import Draft202012Validator

from .common import (DATA, SCHEMA, brief_id, brief_path, load_briefs, load_inbox, load_movements, load_reports,
                     normalize_url, ordered_brief, ordered_report, read_json, report_id, report_path, tidy_inbox,
                     today_ist, write_json)  # noqa: F401

KINDS = ["news", "explainer", "opinion", "reference", "fact-check", "archive", "background", "roundup"]


class CurateError(Exception):
    pass


def add_report(*, url: str, outlet: str, report_date: str, movement: str, summary: str, read: bool, kind: str = "news",
               data: Path = DATA, today: date | None = None, drafted_by: str = "person", extra: dict | None = None) -> Path:
    """Validate and write one report. Raises CurateError with a plain-language message."""
    today = today or today_ist()
    if movement not in load_movements(data):
        raise CurateError(f"Unknown movement '{movement}'. Existing: {', '.join(sorted(load_movements(data)))}")
    key = (movement, normalize_url(url))
    if any((r["movement"], normalize_url(r["url"])) == key for r in load_reports(data)):
        raise CurateError(f"That article is already filed under '{movement}'.")
    report = ordered_report({
        "id": report_id(report_date, outlet, url, movement), "movement": movement, "date": report_date,
        "outlet": outlet, "kind": kind, "url": url, "archive_url": None, "summary": summary.strip(),
        "read": read, "drafted_by": drafted_by, "added": today.isoformat(), **(extra or {}),
    })
    errors = [f"{'/'.join(map(str, e.absolute_path))}: {e.message}"
              for e in Draft202012Validator(read_json(SCHEMA / "report.schema.json")).iter_errors(report)]
    if errors:
        raise CurateError("The report is not valid:\n  - " + "\n  - ".join(errors))
    path = report_path(data, report["id"])
    write_json(path, report)
    return path


def promote(cid: str, *, movement: str | None = None, summary: str | None = None, read: bool = False, kind: str = "news",
            report_date: str | None = None, data: Path = DATA, today: date | None = None,
            accept_unchecked: bool = False) -> Path:
    f = data / "inbox" / f"{cid}.json"
    if not f.exists():
        raise CurateError(f"No inbox candidate '{cid}'. Run `python -m andolan curate list`.")
    c = read_json(f)
    ai = c.get("ai") or {}
    movements = load_movements(data)
    if movement is None:
        movement = ai.get("movement") if ai.get("movement") in movements else c.get("suggested_movement")
        if not movement:
            raise CurateError("No movement guessed for this story; pass --movement <id>.")
    drafted_by = "person"
    if summary is None:
        if not ai.get("summary"):
            raise CurateError("There is no AI draft for this story; pass --summary \"...\".")
        if not ai.get("checks", {}).get("passed") and not accept_unchecked:
            raise CurateError("The AI draft did not pass its checks:\n  - " + "\n  - ".join(ai.get("checks", {}).get("problems", []))
                              + "\nWrite your own with --summary, or pass --accept-unchecked after reading the article.")
        summary, drafted_by = ai["summary"], "ai"
        read = read or ai.get("read_chars", 0) > 300
    d = report_date or c["published"]
    if not d:
        raise CurateError("This candidate has no publication date; pass --date YYYY-MM-DD.")
    path = add_report(url=c["url"], outlet=c["outlet"], report_date=d, movement=movement, summary=summary, read=read,
                      kind=kind, data=data, today=today, drafted_by=drafted_by)
    f.unlink()
    return path


def accept_ai(*, min_score: int = 0, min_confidence: float = 0.6, data: Path = DATA, today: date | None = None) -> list[Path]:
    """Approve every AI draft that passed its checks, is about a movement we already track, and is confident enough.
    Run it only after skimming the drafts in the pull request."""
    movements = load_movements(data)
    written = []
    for c in load_inbox(data):
        ai = c.get("ai") or {}
        if (ai.get("checks", {}).get("passed") and ai.get("is_protest_in_india") and ai.get("movement") in movements
                and ai.get("importance", 0) >= min_score and ai.get("confidence", 0) >= min_confidence and c.get("published")):
            try:
                written.append(promote(c["id"], data=data, today=today))
            except CurateError as e:
                print(f"skip {c['id']}: {e}", file=sys.stderr)
    return written


def reject(cid: str, reason: str = "", data: Path = DATA) -> None:
    f = data / "inbox" / f"{cid}.json"
    if not f.exists():
        raise CurateError(f"No inbox candidate '{cid}'.")
    c = read_json(f)
    line = c["url"] + (f"   # {reason}" if reason else "") + "\n"
    with (data / "rejected.txt").open("a", encoding="utf-8") as fh:
        fh.write(line)
    f.unlink()


def new_movement(mid: str, data: Path = DATA, from_candidate: str | None = None) -> Path:
    path = data / "movements" / f"{mid}.json"
    if path.exists():
        raise CurateError(f"{path.name} already exists.")
    stub = {
        "id": mid, "name": "TODO name", "aliases": [], "keywords": ["TODO"], "cause": "Other", "states": ["Delhi"],
        "places": "TODO", "started": today_ist().isoformat(),
        "about": "TODO: what the protest is about, who is leading it and how the authorities responded. Attribute contested claims.",
        "demands": "TODO",
    }
    if from_candidate:
        c = read_json(data / "inbox" / f"{from_candidate}.json")
        prop = (c.get("ai") or {}).get("new_movement") or {}
        for k in ("name", "short_name", "places"):
            if prop.get(k):
                stub[k] = prop[k]
        if prop.get("states"):
            stub["states"] = prop["states"]
        if prop.get("cause") in ("Elections", "Labour", "Exams", "Agriculture", "Autonomy", "Environment", "Rights", "Land", "Other"):
            stub["cause"] = prop["cause"]
        if c.get("published"):
            stub["started"] = c["published"]
        stub["about"] = "TODO check and expand: " + ((c.get("ai") or {}).get("summary") or "")
    write_json(path, stub)
    return path


# ---------- a whole review at once ----------

def _schema_check(name: str, obj: dict, label: str) -> None:
    errors = [f"{'/'.join(map(str, e.absolute_path)) or '(root)'}: {e.message}"
              for e in Draft202012Validator(read_json(SCHEMA / name)).iter_errors(obj)]
    if errors:
        raise CurateError(f"{label} is not valid:\n  - " + "\n  - ".join(errors))


def _with_copies(cids: list[str], inbox: dict[str, dict], decided: set[str]) -> list[str]:
    """The stories themselves plus any waiting story the collector marked as the same story (duplicate_of), unless a
    copy has a decision of its own."""
    out = list(cids)
    for c in inbox.values():
        if c.get("duplicate_of") in cids and c["id"] not in decided and c["id"] not in out:
            out.append(c["id"])
    return out


def apply_decisions(dec: dict, *, data: Path = DATA, today: date | None = None, check: bool = False) -> dict:
    """Carry out one review: new movements and updates to existing ones, approvals into movements, one-off protests
    (briefs), rejections and expiries. Everything is checked before anything is written, so a mistake leaves the data
    untouched. Writes a log of the review to data/decisions/. Returns counts."""
    today = today or today_ist()
    inbox = {c["id"]: c for c in load_inbox(data)}
    movements = load_movements(data)
    approve = dec.get("approve", [])
    briefs = dec.get("briefs", [])
    reject = dec.get("reject", {})
    expire = dec.get("expire", [])
    drafted_by = dec.get("drafted_by", "ai")

    # 1. every story decided once, every story still waiting
    decided: dict[str, str] = {}
    def claim(cid: str, what: str) -> None:
        if cid not in inbox:
            raise CurateError(f"{what}: '{cid}' is not on the waiting list")
        if cid in decided:
            raise CurateError(f"'{cid}' has two decisions: {decided[cid]} and {what}")
        decided[cid] = what
    for a in approve:
        claim(a["id"], f"approve into {a['movement']}")
        for x in a.get("also", []):
            claim(x, f"copy of {a['id']}")
    for b in briefs:
        if not b.get("ids"):
            raise CurateError(f"brief '{b.get('headline', '?')[:40]}' has no stories")
        for x in b["ids"]:
            claim(x, "other protest")
    for cid in reject:
        claim(cid, "reject")
    for cid in expire:
        claim(cid, "expire")

    # 2. movements: new ones and updates, checked against the schema
    new_ids = set()
    for m in dec.get("new_movements", []):
        if m["id"] in movements or m["id"] in new_ids:
            raise CurateError(f"movement '{m['id']}' already exists")
        _schema_check("movement.schema.json", m, f"new movement {m['id']}")
        new_ids.add(m["id"])
    known = set(movements) | new_ids
    updated: dict[str, dict] = {}
    for mid, upd in dec.get("movement_updates", {}).items():
        if mid not in movements:
            raise CurateError(f"update for unknown movement '{mid}'")
        m = dict(movements[mid])
        for k, v in upd.items():
            if k == "context" and m.get("context"):
                m["context"] = {**m["context"], **v, "updated": today.isoformat()}
            elif v is None:
                m.pop(k, None)
            else:
                m[k] = v
        _schema_check("movement.schema.json", m, f"update to {mid}")
        updated[mid] = m
    for a in approve:
        if a["movement"] not in known:
            raise CurateError(f"approve {a['id']}: unknown movement '{a['movement']}'")

    # 3. build every report and brief before writing any
    reports = []
    existing = {(r["movement"], normalize_url(r["url"])) for r in load_reports(data)}
    for a in approve:
        c = inbox[a["id"]]
        d = a.get("date") or c.get("published")
        if not d:
            raise CurateError(f"approve {a['id']}: the story has no date; add \"date\"")
        copies = _with_copies([a["id"]], inbox, set(decided)) + [x for x in a.get("also", [])]
        also = []
        for x in dict.fromkeys(copies):
            if x != a["id"]:
                also.append({"outlet": inbox[x]["outlet"][:80], "url": inbox[x]["url"]})
                decided.setdefault(x, f"copy of {a['id']}")
        extra = {k: a[k] for k in ("quote", "place", "lang") if a.get(k)}
        if also:
            extra["also_in"] = also
        outlet = a.get("outlet") or c["outlet"]
        report = ordered_report({
            "id": report_id(d, outlet, c["url"], a["movement"]), "movement": a["movement"], "date": d, "outlet": outlet,
            "kind": a.get("kind", "news"), "url": c["url"], "archive_url": None, "summary": a["summary"].strip(),
            "read": bool(a.get("read", False)), "drafted_by": a.get("drafted_by", drafted_by), "added": today.isoformat(), **extra})
        _schema_check("report.schema.json", report, f"report for {a['id']}")
        key = (a["movement"], normalize_url(c["url"]))
        if key in existing:
            raise CurateError(f"approve {a['id']}: already filed under {a['movement']}")
        existing.add(key)
        reports.append(report)
    brief_objs = []
    taken = {normalize_url(s["url"]) for b in load_briefs(data) for s in b["sources"]}
    for b in briefs:
        ids = list(dict.fromkeys(_with_copies(b["ids"], inbox, set(decided))))
        for x in ids:
            decided.setdefault(x, "other protest (copy)")
        stories = [inbox[x] for x in ids]
        dated = sorted(s["published"] for s in stories if s.get("published"))
        d = b.get("date") or (dated[0] if dated else None)
        if not d:
            raise CurateError(f"brief '{b['headline'][:40]}': no story has a date; add \"date\"")
        outlets = b.get("outlets", {})
        sources = [{"outlet": (outlets.get(s["id"]) or s["outlet"])[:80], "url": s["url"], "date": s.get("published") or d}
                   for s in sorted(stories, key=lambda s: s.get("published") or d)]
        obj = ordered_brief({
            "id": brief_id(d, b["place"], sources[0]["url"]), "date": d, "headline": b["headline"].strip(), "place": b["place"],
            "states": b["states"], "location": b.get("location"), "cause": b["cause"], "sources": sources,
            "movement": b.get("movement"), "drafted_by": b.get("drafted_by", drafted_by), "added": today.isoformat()})
        obj = {k: v for k, v in obj.items() if v is not None}
        _schema_check("brief.schema.json", obj, f"brief '{b['headline'][:40]}'")
        if obj.get("movement") and obj["movement"] not in known:
            raise CurateError(f"brief '{b['headline'][:40]}': unknown movement '{obj['movement']}'")
        for s in sources:
            if normalize_url(s["url"]) in taken:
                raise CurateError(f"brief '{b['headline'][:40]}': {s['url']} is already in another brief")
            taken.add(normalize_url(s["url"]))
        brief_objs.append(obj)
    # a rejected story takes its copies with it
    reject_all = dict(reject)
    for cid, why in reject.items():
        for x in _with_copies([cid], inbox, set(decided)):
            if x != cid:
                reject_all[x] = f"Same story as {cid}: {why}" if why else f"Same story as {cid}"
                decided.setdefault(x, "reject (copy)")

    counts = {"new_movements": len(new_ids), "updated_movements": len(updated), "approved": len(reports),
              "folded_copies": sum(len(r.get("also_in", [])) for r in reports), "briefs": len(brief_objs),
              "brief_stories": sum(len(b["sources"]) for b in brief_objs), "rejected": len(reject_all),
              "expired": len(expire), "still_waiting": len(inbox) - len(decided)}
    if check:
        return counts

    # 4. write
    for m in dec.get("new_movements", []):
        write_json(data / "movements" / f"{m['id']}.json", m)
    for mid, m in updated.items():
        write_json(data / "movements" / f"{mid}.json", m)
    for r in reports:
        write_json(report_path(data, r["id"]), r)
    for b in brief_objs:
        write_json(brief_path(data, b["id"]), b)
    if reject_all:
        with (data / "rejected.txt").open("a", encoding="utf-8") as fh:
            for cid, why in reject_all.items():
                fh.write(inbox[cid]["url"] + (f"   # {why}" if why else "") + "\n")
    if expire:
        with (data / "expired.txt").open("a", encoding="utf-8") as fh:
            for cid in expire:
                fh.write(f"{inbox[cid]['url']}   # expired unreviewed on {today.isoformat()} (collected {inbox[cid]['collected']})\n")
    for cid in decided:
        f = data / "inbox" / f"{cid}.json"
        if f.exists():
            f.unlink()
    tidy_inbox(data)

    # 5. the log: what was decided, and how each feed did
    feeds: dict[str, dict[str, int]] = {}
    for cid, what in decided.items():
        kind = ("approved" if what.startswith(("approve", "copy of")) else "other protest" if what.startswith("other protest")
                else "rejected" if what.startswith("reject") else "expired")
        f = feeds.setdefault(inbox[cid].get("feed") or "(not recorded)", {})
        f[kind] = f.get(kind, 0) + 1
    log = {"date": today.isoformat(), "counts": counts, "feeds": dict(sorted(feeds.items())), "decisions": dec}
    name = data / "decisions" / f"{today.isoformat()}.json"
    n = 2
    while name.exists():
        name = data / "decisions" / f"{today.isoformat()}-{n}.json"
        n += 1
    write_json(name, log)
    counts["log"] = str(name.relative_to(data))
    return counts


def pending(*, data: Path = DATA, since: str | None = None) -> list[dict]:
    """The waiting list in a compact form for reviewing: newest first, copies of one story together."""
    movements = load_movements(data)
    rows = []
    for c in load_inbox(data):
        if since and (c.get("published") or c["collected"]) < since:
            continue
        ai = c.get("ai") or {}
        # the quotes the AI step found in the article; any it flagged as not in the text are left out
        bad = " ".join((ai.get("checks") or {}).get("problems") or [])
        quotes = [f["quote"].strip() for f in ai.get("facts") or []
                  if (f.get("quote") or "").strip() and f["quote"].strip()[:40] not in bad and f["quote"].strip() != c["title"]][:3]
        rows.append({
            "id": c["id"], "published": c.get("published"), "collected": c["collected"], "expires": c.get("expires"),
            "outlet": c["outlet"], "feed": c.get("feed"), "title": c["title"], "url": c["url"],
            "duplicate_of": c.get("duplicate_of"),
            "guess": ai.get("movement") if ai.get("movement") in movements else (c.get("suggested_movement") or ai.get("movement")),
            "protest_in_india": ai.get("is_protest_in_india"), "read_chars": ai.get("read_chars"),
            "draft": ai.get("summary"), "quotes": quotes,
        })
    rows.sort(key=lambda r: (r["published"] or r["collected"], r["id"]), reverse=True)
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="andolan curate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    p = sub.add_parser("promote"); p.add_argument("id"); p.add_argument("--movement")
    p.add_argument("--summary"); p.add_argument("--read", action="store_true", help="you read the full article")
    p.add_argument("--kind", choices=KINDS, default="news"); p.add_argument("--date")
    p.add_argument("--accept-unchecked", action="store_true", help="use an AI draft that failed its checks (read the article first)")
    x = sub.add_parser("accept-ai"); x.add_argument("--min-score", type=int, default=0)
    r = sub.add_parser("reject"); r.add_argument("id"); r.add_argument("--reason", default="")
    a = sub.add_parser("add"); a.add_argument("--url", required=True); a.add_argument("--outlet", required=True)
    a.add_argument("--date", required=True); a.add_argument("--movement", required=True); a.add_argument("--summary", required=True)
    a.add_argument("--read", action="store_true"); a.add_argument("--kind", choices=KINDS, default="news")
    n = sub.add_parser("new-movement"); n.add_argument("id"); n.add_argument("--from", dest="from_candidate")
    sub.add_parser("tidy", help="remove inbox stories that are already published or rejected")
    ex = sub.add_parser("expire", help="move stories waiting longer than inbox_expiry_days (config/terms.json) to data/expired.txt")
    ex.add_argument("--days", type=int, help="override inbox_expiry_days")
    pe = sub.add_parser("pending", help="the waiting list, compact, for reviewing")
    pe.add_argument("--since", help="only stories published (or collected) on or after this date")
    pe.add_argument("--json", action="store_true")
    ap_ = sub.add_parser("apply", help="carry out a whole review from a decisions file")
    ap_.add_argument("file", type=Path); ap_.add_argument("--check", action="store_true", help="check only, write nothing")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "list":
            inbox = sorted(load_inbox(), key=lambda c: (-((c.get("ai") or {}).get("importance") or 0), c["published"] or ""))
            for c in inbox:
                ai = c.get("ai") or {}
                guess = ai.get("movement") or c["suggested_movement"] or "unsorted"
                state = ("score %3d, %s" % (ai["importance"], "checks passed" if ai["checks"]["passed"] else "needs checking")) if ai else "no AI draft"
                print(f"{c['id']}  {c['published'] or '----------'}  [{guess}]  {c['outlet']}: {c['title']}\n            {state}\n            {c['url']}")
                if ai.get("summary"):
                    print(f"            draft: {ai['summary']}")
            print(f"\n{len(inbox)} candidate(s)")
        elif args.cmd == "promote":
            print("wrote", promote(args.id, movement=args.movement, summary=args.summary, read=args.read, kind=args.kind,
                                   report_date=args.date, accept_unchecked=args.accept_unchecked))
        elif args.cmd == "accept-ai":
            done = accept_ai(min_score=args.min_score)
            print(f"approved {len(done)} AI draft(s)")
        elif args.cmd == "reject":
            reject(args.id, args.reason); print("rejected", args.id)
        elif args.cmd == "add":
            print("wrote", add_report(url=args.url, outlet=args.outlet, report_date=args.date, movement=args.movement,
                                      summary=args.summary, read=args.read, kind=args.kind))
        elif args.cmd == "tidy":
            gone = tidy_inbox()
            print(f"removed {len(gone)} inbox stor{'y' if len(gone) == 1 else 'ies'} already published or rejected" + (": " + ", ".join(gone) if gone else ""))
        elif args.cmd == "expire":
            import json
            from .collect import expire_inbox
            from .common import ROOT
            days = args.days or json.loads((ROOT / "config" / "terms.json").read_text(encoding="utf-8")).get("inbox_expiry_days", 30)
            gone = expire_inbox(DATA, today_ist(), days)
            print(f"{len(gone)} stor{'y' if len(gone) == 1 else 'ies'} waited more than {days} days and left the waiting list")
        elif args.cmd == "pending":
            rows = pending(since=args.since)
            if args.json:
                import json
                print(json.dumps(rows, ensure_ascii=False, indent=1))
            else:
                for r in rows:
                    flag = "" if r["protest_in_india"] in (None, True) else " [AI: not a protest in India]"
                    dup = f" [same story as {r['duplicate_of']}]" if r["duplicate_of"] else ""
                    print(f"{r['id']}  {r['published'] or '----------'}  {r['outlet']}  [{r['guess'] or '-'}]{flag}{dup}\n    {r['title']}")
                    for q in r["quotes"]:
                        print(f"      > {str(q)[:220]}")
                print(f"\n{len(rows)} waiting")
        elif args.cmd == "apply":
            import json
            counts = apply_decisions(json.loads(args.file.read_text(encoding="utf-8")), check=args.check)
            print(("Would apply: " if args.check else "Applied: ") + ", ".join(f"{k} {v}" for k, v in counts.items()))
        elif args.cmd == "new-movement":
            print("wrote", new_movement(args.id, from_candidate=args.from_candidate), "\nFill in every TODO, then add a first report with `curate add` or `curate promote`.")
    except CurateError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0

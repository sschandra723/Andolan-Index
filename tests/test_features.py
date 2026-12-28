"""Other protests (briefs), approval runs (curate apply), the collector's filters, duplicates and expiry, the new build
outputs (feeds, weeks, search, trimmed page data) and the link-preview images."""
import json
import re
import shutil
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from jsonschema import Draft202012Validator

from andolan import build, collect, curate, validate
from andolan.common import (DATA, ROOT, SCHEMA, brief_id, load_briefs, load_inbox, load_regions, load_reports, normalize_url,
                            read_json, write_json)

from test_pipeline import CHECK_DAY

DAY = CHECK_DAY                      # the newest day in the dataset, so every story written below is "recent"
D = DAY.isoformat()
D1 = (DAY - timedelta(days=1)).isoformat()


def story(cid: str, url: str, title: str, *, published: str = D1, collected: str = D, outlet: str = "Example Times",
          feed: str = "Example feed", **extra) -> dict:
    c = {"id": cid, "url": url, "title": title, "outlet": outlet, "published": published, "collected": collected,
         "expires": (date.fromisoformat(collected) + timedelta(days=30)).isoformat(), "feed": feed,
         "suggested_movement": None, "score": 0, "matched": [], "alternatives": [], **extra}
    return c


class Data(unittest.TestCase):
    """A copy of the real dataset with an empty waiting list."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.data = self.dir / "data"
        shutil.copytree(DATA, self.data)
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        for f in (self.data / "inbox").glob("*.json"):
            f.unlink()

    def put(self, *stories: dict) -> None:
        for c in stories:
            write_json(self.data / "inbox" / f"{c['id']}.json", c)

    def errors(self, warnings=None):
        return validate.check_dataset(self.data, DAY, warnings=warnings)


class TestSchemasAndRegions(unittest.TestCase):
    def test_schemas_are_valid(self):
        for name in ("movement", "report", "candidate", "brief"):
            Draft202012Validator.check_schema(read_json(SCHEMA / f"{name}.schema.json"))

    def test_every_state_is_in_exactly_one_region(self):
        states = read_json(SCHEMA / "movement.schema.json")["$defs"]["state"]["enum"]
        seen: dict[str, str] = {}
        for r in load_regions():
            for s in r["states"]:
                self.assertNotIn(s, seen, f"{s} is in {seen.get(s)} and {r['id']}")
                seen[s] = r["id"]
        self.assertEqual(set(seen), set(states) - {"Nationwide"})

    def test_map_names_every_state_as_the_data_does(self):
        states = set(read_json(SCHEMA / "movement.schema.json")["$defs"]["state"]["enum"]) - {"Nationwide"}
        on_map = {s["name"] for s in read_json(ROOT / "site_src" / "india-map.json")["states"]}
        self.assertEqual(on_map, states)


class TestBriefsAndMovementFields(Data):
    def brief(self, **over) -> dict:
        url = over.pop("url", "https://example.test/fish-vendors-sit-in")
        b = {"date": D1, "headline": "Fish vendors at a city market staged a sit-in against being moved to a new site",
             "place": "Mumbai", "states": ["Maharashtra"], "cause": "Labour",
             "sources": [{"outlet": "Example Times", "url": url, "date": D1}], "drafted_by": "ai", "added": D}
        b.update(over)
        b["id"] = over.get("id") or brief_id(b["date"], b["place"], b["sources"][0]["url"])
        return b

    def write_brief(self, b: dict) -> Path:
        p = self.data / "briefs" / b["id"][:4] / b["id"][5:7] / f"{b['id']}.json"
        write_json(p, b)
        return p

    def test_a_good_brief_passes(self):
        before = len(load_briefs(self.data))
        self.write_brief(self.brief(location={"lat": 18.94, "lon": 72.835}))
        self.assertEqual(self.errors(), [])
        self.assertEqual(len(load_briefs(self.data)), before + 1)

    def test_brief_mistakes_are_caught(self):
        p = self.write_brief(self.brief(movement="no-such-movement"))
        self.assertTrue(any("no-such-movement" in e for e in self.errors()), self.errors())
        p.unlink()
        future = (DAY + timedelta(days=3)).isoformat()
        p = self.write_brief(self.brief(date=future, sources=[{"outlet": "Example Times", "url": "https://example.test/f", "date": future}]))
        self.assertTrue(any("future" in e for e in self.errors()), self.errors())
        p.unlink()
        bad = self.brief()
        bad["id"] = bad["id"][:-4] + "zzzz"
        p = self.write_brief(bad)
        self.assertTrue(self.errors())                                  # an id that does not follow the formula
        p.unlink()
        self.write_brief(self.brief())
        self.write_brief(self.brief(place="Thane"))                    # same link in two briefs
        self.assertTrue(any("already a source of" in e for e in self.errors()), self.errors())

    def test_movement_fields_are_checked(self):
        p = self.data / "movements" / "anti-sir-2026.json"
        m = read_json(p)
        rid = next(r["id"] for r in load_reports(self.data) if r["movement"] == "anti-sir-2026")
        m.update({"organisers": ["Opposition parties"], "related": ["neet-jantar-mantar-2026"],
                  "timeline": [{"date": "2026-11-05", "text": "Opposition parties march to the Election Commission."},
                               {"date": "2026-11-20", "text": "Second march, after the revision was extended.", "report": rid}],
                  "outcome": {"status": "unresolved", "text": "The revision continues while the protests go on, the parties say."}})
        write_json(p, m)
        self.assertEqual(self.errors(), [])
        for change, needle in (({"related": ["anti-sir-2026"]}, "itself"), ({"related": ["no-such-movement"]}, "no-such-movement"),
                               ({"timeline": list(reversed(m["timeline"]))}, "oldest first"),
                               ({"outcome": {"status": "called off", "date": "2020-01-01", "text": "Called off long before it began, apparently."}}, "before")):
            write_json(p, {**m, **change})
            errs = self.errors()
            self.assertTrue(any(needle in e for e in errs), (change, errs))
        write_json(p, {**m, "outcome": {"status": "won", "text": "Not one of the allowed statuses at all."}})
        self.assertTrue(self.errors())


class TestApply(Data):
    def setUp(self):
        super().setUp()
        self.put(
            story("a000000001", "https://example.test/sir-march", "Opposition marches against voter roll revision in Kolkata"),
            story("a000000002", "https://other.test/sir-march-copy", "Opposition marches against voter roll revision in Kolkata",
                  outlet="Other Paper (PTI)", duplicate_of="a000000001"),
            story("a000000003", "https://third.test/sir", "Kolkata march over SIR draws thousands", outlet="Third Daily"),
            story("b000000001", "https://example.test/fish", "Fish vendors stage sit-in at Mumbai market"),
            story("b000000002", "https://other.test/fish", "Mumbai fish vendors protest relocation", outlet="Other Paper", feed="Second feed"),
            story("c000000001", "https://example.test/cricket", "Cricket team protests umpire's decision"),
            story("c000000002", "https://other.test/cricket", "Cricket team protests umpire's decision", outlet="Other Paper",
                  duplicate_of="c000000001"),
            story("d000000001", "https://example.test/old", "An old story nobody got to", collected="2026-11-01"),
            story("e000000001", "https://example.test/later", "A story left for the next run"),
        )
        self.decisions = {
            "approve": [{"id": "a000000001", "movement": "anti-sir-2026", "place": "Kolkata", "read": True,
                         "summary": "Opposition parties marched in Kolkata against the revision of the voter rolls.",
                         "also": ["a000000003"]}],
            "briefs": [{"ids": ["b000000001", "b000000002"], "place": "Mumbai", "states": ["Maharashtra"], "cause": "Labour",
                        "headline": "Fish vendors at a Mumbai market staged a sit-in against being moved to a new site",
                        "location": {"lat": 18.94, "lon": 72.835}}],
            "reject": {"c000000001": "Sports story, not a protest"},
            "expire": ["d000000001"],
            "movement_updates": {"anti-sir-2026": {"organisers": ["Opposition parties"]}},
        }

    def test_check_writes_nothing(self):
        before = sorted(p.name for p in (self.data / "inbox").glob("*.json"))
        logs = sorted((self.data / "decisions").glob("*.json")) if (self.data / "decisions").exists() else []
        counts = curate.apply_decisions(self.decisions, data=self.data, today=DAY, check=True)
        self.assertEqual(counts["approved"], 1)
        self.assertEqual(counts["folded_copies"], 2)
        self.assertEqual(sorted(p.name for p in (self.data / "inbox").glob("*.json")), before)
        self.assertEqual(sorted((self.data / "decisions").glob("*.json")) if (self.data / "decisions").exists() else [], logs)

    def test_a_whole_review(self):
        n_reports = len(load_reports(self.data))
        counts = curate.apply_decisions(self.decisions, data=self.data, today=DAY)
        self.assertEqual({k: v for k, v in counts.items() if k != "log"},
                         {"new_movements": 0, "updated_movements": 1, "approved": 1, "folded_copies": 2, "briefs": 1,
                          "brief_stories": 2, "rejected": 2, "expired": 1, "still_waiting": 1})
        # the report, with both copies listed as "also in"
        reports = load_reports(self.data)
        self.assertEqual(len(reports), n_reports + 1)
        r = next(r for r in reports if normalize_url(r["url"]) == "example.test/sir-march")
        self.assertEqual(r["place"], "Kolkata")
        self.assertTrue(r["read"])
        self.assertEqual(r["drafted_by"], "ai")
        self.assertEqual({a["url"] for a in r["also_in"]}, {"https://other.test/sir-march-copy", "https://third.test/sir"})
        # the other protest, with both outlets
        b = next(b for b in load_briefs(self.data) if b["id"] == brief_id(D1, "Mumbai", "https://example.test/fish"))
        self.assertEqual([s["outlet"] for s in b["sources"]], ["Example Times", "Other Paper"])
        # the rejected story took its copy with it; the old story is on the expired list
        rejected = (self.data / "rejected.txt").read_text(encoding="utf-8")
        self.assertIn("https://example.test/cricket   # Sports story", rejected)
        self.assertIn("https://other.test/cricket   # Same story as c000000001", rejected)
        self.assertIn("https://example.test/old   # expired unreviewed", (self.data / "expired.txt").read_text(encoding="utf-8"))
        self.assertEqual([c["id"] for c in load_inbox(self.data)], ["e000000001"])
        self.assertEqual(read_json(self.data / "movements" / "anti-sir-2026.json")["organisers"], ["Opposition parties"])
        # the log
        log = read_json(self.data / counts["log"])
        self.assertEqual(log["counts"]["briefs"], 1)
        self.assertEqual(log["feeds"]["Example feed"], {"approved": 3, "other protest": 1, "rejected": 2, "expired": 1})
        self.assertEqual(log["feeds"]["Second feed"], {"other protest": 1})
        self.assertEqual(self.errors(), [])
        # the collector never brings any of them back
        self.assertEqual(collect.collect([], data=self.data, today=DAY), [])
        known = {normalize_url(s["url"]) for s in b["sources"]}
        self.assertIn("other.test/fish", known)

    def test_mistakes_change_nothing(self):
        before = {p.name: p.read_bytes() for p in (self.data / "inbox").glob("*.json")}
        briefs = load_briefs(self.data)
        for broken in (
            {**self.decisions, "reject": {**self.decisions["reject"], "a000000001": "decided twice"}},
            {**self.decisions, "approve": [{**self.decisions["approve"][0], "movement": "no-such-movement"}]},
            {**self.decisions, "expire": ["ffffffffff"]},
            {**self.decisions, "briefs": [{**self.decisions["briefs"][0], "cause": "Not a cause"}]},
            {**self.decisions, "approve": [{**self.decisions["approve"][0], "summary": "Too short."}]},
            {**self.decisions, "movement_updates": {"anti-sir-2026": {"outcome": {"status": "won"}}}},
        ):
            with self.assertRaises(curate.CurateError, msg=str(broken)[:120]):
                curate.apply_decisions(broken, data=self.data, today=DAY)
        self.assertEqual({p.name: p.read_bytes() for p in (self.data / "inbox").glob("*.json")}, before)
        self.assertEqual(load_briefs(self.data), briefs)

    def test_pending_lists_newest_first_with_copies_marked(self):
        rows = curate.pending(data=self.data)
        self.assertEqual(len(rows), 9)
        days = [r["published"] for r in rows]
        self.assertEqual(days, sorted(days, reverse=True))
        copy = next(r for r in rows if r["id"] == "a000000002")
        self.assertEqual(copy["duplicate_of"], "a000000001")
        self.assertEqual(copy["feed"], "Example feed")


class TestCollector(Data):
    def test_skip_filters(self):
        terms = {"skip_terms": ["horoscope", "cricket"]}
        feed = {"name": "Greater Kashmir", "skip_url_parts": ["/sports/"], "skip_terms": ["felicitat"]}
        item = lambda link, title: {"link": link, "title": title, "snippet": ""}   # noqa: E731
        self.assertTrue(collect.skipped(item("https://gk.test/sports/protest-at-stadium", "Fans protest at stadium"), feed, terms))
        self.assertTrue(collect.skipped(item("https://gk.test/india/x", "Cricket fans protest ticket prices"), feed, terms))
        self.assertTrue(collect.skipped(item("https://gk.test/india/x", "Protesting staff felicitated"), feed, terms))
        self.assertFalse(collect.skipped(item("https://gk.test/kashmir/x", "Doctors protest unpaid stipends"), feed, terms))
        self.assertFalse(collect.skipped(item("https://gk.test/kashmir/x", "Doctors protest unpaid stipends"), {"name": "x"}, terms))

    def test_the_real_skip_terms_never_match_an_approved_headline_slug(self):
        terms = read_json(ROOT / "config" / "terms.json")
        hits = [r["url"] for r in load_reports(self.data)
                if collect.find_terms(r["url"].rsplit("/", 2)[-2 if r["url"].endswith("/") else -1].replace("-", " "), terms["skip_terms"])]
        self.assertEqual(hits, [])

    def test_same_story_from_two_outlets(self):
        a = {"title": "Farmers detained in Amritsar - The Tribune", "published": D1}
        b = {"title": "Farmers detained in Amritsar | Latest News India", "published": D}
        self.assertTrue(collect.same_story(a, b))
        self.assertFalse(collect.same_story(a, {**b, "published": (DAY + timedelta(days=9)).isoformat()}))
        self.assertFalse(collect.same_story(a, {"title": "Farmers protest in Amritsar", "published": D}))
        cand = {"id": "n000000001", **b}
        collect.mark_duplicate(cand, [{"id": "o000000001", **a}])
        self.assertEqual(cand["duplicate_of"], "o000000001")

    def test_stories_expire_after_thirty_days(self):
        old = story("f000000001", "https://example.test/old", "Old", collected=(DAY - timedelta(days=31)).isoformat())
        edge = story("f000000002", "https://example.test/edge", "Edge", collected=(DAY - timedelta(days=30)).isoformat())
        nodate = story("f000000003", "https://example.test/nodate", "No expiry yet", collected=(DAY - timedelta(days=40)).isoformat())
        nodate.pop("expires")
        self.put(old, edge, nodate)
        gone = collect.expire_inbox(self.data, DAY, 30)
        self.assertEqual(sorted(c["id"] for c in gone), ["f000000001", "f000000003"])
        self.assertEqual([c["id"] for c in load_inbox(self.data)], ["f000000002"])
        self.assertIn("https://example.test/old   # expired unreviewed", (self.data / "expired.txt").read_text(encoding="utf-8"))
        self.assertEqual(self.errors(), [])

    def test_collect_records_feed_expiry_and_copies(self):
        rss = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>Farmers protest in Amritsar over crop prices</title><link>https://one.test/farmers-amritsar</link><pubDate>%s</pubDate></item>
<item><title>Farmers protest in Amritsar over crop prices - Other Paper</title><link>https://two.test/farmers</link><pubDate>%s</pubDate></item>
<item><title>Horoscope: protest signs in your stars</title><link>https://one.test/horoscope</link><pubDate>%s</pubDate></item>
</channel></rss>""" % ((DAY.strftime("%a, %d %b %Y 06:00:00 +0530").encode(),) * 3)
        terms = read_json(ROOT / "config" / "terms.json")
        new = collect.collect([({"name": "Punjab desk"}, rss)], data=self.data, today=DAY, terms=terms)
        self.assertEqual(len(new), 2)
        first, second = new
        self.assertEqual(first["feed"], "Punjab desk")
        self.assertEqual(first["expires"], (DAY + timedelta(days=30)).isoformat())
        self.assertEqual(second["duplicate_of"], first["id"])
        self.assertEqual(self.errors(), [])


class TestBuildOutputs(Data):
    def setUp(self):
        super().setUp()
        b = {"date": D1, "headline": "Fish vendors at a Mumbai market staged a sit-in against being moved to a new site",
             "place": "Mumbai", "states": ["Maharashtra"], "location": {"lat": 18.94, "lon": 72.835}, "cause": "Labour",
             "sources": [{"outlet": "Example Times", "url": "https://example.test/fish", "date": D1},
                         {"outlet": "Other Paper", "url": "https://other.test/fish", "date": D}], "drafted_by": "ai", "added": D}
        b["id"] = brief_id(D1, "Mumbai", "https://example.test/fish")
        write_json(self.data / "briefs" / D1[:4] / D1[5:7] / f"{b['id']}.json", b)
        self.brief = b
        self.n_briefs = len(load_briefs(self.data))
        self.out = self.dir / "site"
        self.stats = build.build(out=self.out, today=DAY, data=self.data)

    def test_other_protests_search_feeds_and_weeks(self):
        self.assertEqual(self.stats["briefs"], self.n_briefs)
        briefs = read_json(self.out / "data" / "briefs.json")
        self.assertIn(self.brief["id"], [b["id"] for b in briefs])
        self.assertEqual([b["date"] for b in briefs], sorted((b["date"] for b in briefs), reverse=True))   # newest first
        self.assertIn("Fish vendors", (self.out / "data" / "briefs.csv").read_text(encoding="utf-8"))
        index = (self.out / "index.html").read_text(encoding="utf-8")
        page = json.loads(re.search(r'<script type="application/json" id="andolan-data">(.*?)</script>', index, re.S).group(1))
        mine = next(b for b in page["briefs"] if b["id"] == self.brief["id"])
        self.assertEqual(mine["n"], 2)                                     # reported by two outlets
        self.assertTrue(all(b["date"] >= (DAY - timedelta(days=30)).isoformat() for b in page["briefs"]))
        self.assertEqual(page["briefs_total"], self.n_briefs)
        self.assertEqual({r["id"] for r in page["regions"]}, {r["id"] for r in load_regions()})
        self.assertRegex(page["week"], r"^\d{4}-W\d{2}$")
        # search covers report summaries and other protests
        search = read_json(self.out / "data" / "search.json")
        self.assertEqual(len(search["r"]), len(load_reports(self.data)))
        self.assertIn(self.brief["id"], [row[0] for row in search["b"]])
        # feeds: the main one carries other protests; each movement has its own
        self.assertIn("Fish vendors", (self.out / "feed.xml").read_text(encoding="utf-8"))
        sir_feed = (self.out / "m" / "anti-sir-2026.xml").read_text(encoding="utf-8")
        self.assertEqual(sir_feed.count("<entry>"), min(50, sum(r["movement"] == "anti-sir-2026" for r in load_reports(self.data))))
        # the week page has the movements' reports and the other protest, and links to its neighbours
        # read the brief's own week: when DAY is a Monday, D1 falls in the week before page["week"]
        iso = date.fromisoformat(D1).isocalendar()
        week = (self.out / "week" / f"{iso[0]}-W{iso[1]:02d}.html").read_text(encoding="utf-8")
        self.assertIn("Fish vendors", week)
        self.assertIn("Previous week", week)
        self.assertIn(f"week/{page['week']}.html", (self.out / "sitemap.xml").read_text(encoding="utf-8"))
        self.assertIn(page["week"], (self.out / "week" / "index.html").read_text(encoding="utf-8"))

    def test_share_images_and_link_previews(self):
        sir = (self.out / "m" / "anti-sir-2026.html").read_text(encoding="utf-8")
        img = re.search(r'<meta property="og:image" content="([^"]+)"', sir).group(1)
        self.assertTrue(img.startswith("https://") and img.endswith(".png"), img)
        name = img.rsplit("/", 1)[-1]
        self.assertTrue((self.out / "share" / name).exists(), name)
        self.assertIn('name="twitter:card" content="summary_large_image"', sir)
        self.assertIn('href="anti-sir-2026.xml"', sir)                    # the movement's own feed is announced


try:
    import PIL  # noqa: F401
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False


@unittest.skipUnless(HAVE_PIL, "needs Pillow")
class TestShareImages(unittest.TestCase):
    def test_images_are_made_once_and_only_rewritten_when_they_change(self):
        from andolan import share
        from PIL import Image
        out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        written = share.make(["anti-sir-2026"], today=DAY, out=out)
        self.assertEqual([p.name for p in written], ["anti-sir-2026.png"])
        self.assertEqual(Image.open(written[0]).size, (1200, 630))
        self.assertEqual(share.make(["anti-sir-2026"], today=DAY, out=out), [])   # unchanged: not written again


if __name__ == "__main__":
    unittest.main()

# Andolan Index

A public archive of protest movements in India, plus the tools that keep it current.

Every movement is a named file. Every news report about it is a small JSON file filed under that movement. A script
finds new stories, a person reviews them, and a static site and open data downloads are rebuilt from the result.

```
data/movements/*.json          one file per movement (name, aliases, keywords, demands, dates, outcome, timeline)
data/reports/YYYY/MM/*.json    one file per article, filed under a movement
data/briefs/YYYY/MM/*.json     one file per one-off protest that is not part of a movement ("other protests")
data/inbox/*.json              stories the collector found, waiting for review (they expire after 30 days)
data/decisions/*.json          the log of each approval run: every decision, and how each feed's stories went
data/directory.json            other archive sites we link to instead of copying
data/rejected.txt              URLs a reviewer turned down, so they are not suggested again
data/expired.txt               URLs that waited 30 days without a decision, so they are not suggested again
schema/                        JSON Schemas: the contract for every file above
andolan/                       the tools (Python 3.10+)
config/                        feeds, search terms, regions, site settings
site_src/                      the page's script and styles, the map, and the link-preview images (share/)
docs/approval-run.md           the twice-weekly approval run, step by step
```

## Quick start

```bash
pip install -r requirements.txt
python -m andolan validate           # check all data
python -m unittest discover -s tests # run the tests
python -m andolan build              # writes ./site
python -m http.server -d site 8000   # open http://localhost:8000
python -m andolan share              # remake the link-preview images (needs Pillow; see "The site")
```

## The AI assistant

After the collector finds stories, `python -m andolan ai` reads each one and drafts what an editor needs:

- which movement it belongs to (or a proposal for a new one), and whether it is about a protest in India at all;
- a one- or two-sentence summary in English, even for Hindi and other languages, with the exact quote from the
  article behind every fact;
- signals such as detentions, deaths, internet shutdowns or court orders, and a suggested update to the movement's
  background when something big happens.

Code then checks the draft: every quote must appear in the article, and every number and (for English articles)
every name in the summary must too. Importance is a fixed formula, published on the site's "How this works" page:
outlets covering the movement in the last 48 hours, growth in coverage, and the signals above. The pull request lists
stories from most to least important, each with its draft and check result.

**Which model.** Set in `config/ai.json`:

| `provider` | What runs | Needs | Notes |
|---|---|---|---|
| `ollama` (default) | the open model `qwen3:4b` through [Ollama](https://ollama.com), on GitHub's machine during the scheduled run | nothing: no key, no payment | runs while your computer is off; about a 2.5 GB download, cached between runs; slower and less precise than a hosted model, so check its drafts closely |
| `ollama` on your own computer | any Ollama model, e.g. `qwen3:8b` | Ollama installed and running; set `OLLAMA_HOST` | the writing step works without internet; finding and reading articles still needs it |
| `anthropic` | Claude Haiku 5.5 (`claude-haiku-5-5`) through the Anthropic API | an `ANTHROPIC_API_KEY` repository secret | most accurate, best with Indian languages; a small cost per article |
| `off` | nothing | | the collector and keyword matching only |

**How much it can do without you.** `autonomy` in the same file:

- `review`: nothing appears on the site until an editor approves it.
- `links` (default): the headlines and links of stories waiting for review also appear on the front page, labelled
  "Waiting for review". The model's own text is never shown until an editor approves it. Only stories that have a
  date, are from the last 14 days (`waiting_days` in `config/site.json`) and are not already published are listed.

Editors approve drafts with `python -m andolan curate promote <id>` (uses the AI draft if it passed its checks) or
`python -m andolan curate accept-ai` (every draft that passed its checks, for movements already tracked, with
confidence of at least 0.6). Approved reports are labelled "AI-drafted, editor-approved" on the site.

Article text is fetched only to draft the summary (robots.txt is respected) and is never stored. The model is told
to treat article text as data, and code checks its output against the article, which limits what a page with
hidden instructions can make it do; an editor's approval is the final safeguard.

## The loop

1. **Collect, then draft.** The AI assistant drafts each story right after collection (see above).
   **Collect.** `python -m andolan collect` reads the feeds in `config/feeds.json`, keeps stories that look like protest
   coverage, guesses the movement, and writes candidates to `data/inbox/`. It stores the headline, link, outlet and date
   only. The feeds cover about 40 sources, including The Hindu's state editions and papers in the Northeast and
   Kashmir, plus Bing News searches by region: each of those stories is credited to the outlet that published it and
   linked directly. A feed can be limited to India (`require_india`) or to stories naming certain places
   (`require_terms`), and can skip sections (`skip_url_parts`) or headlines (`skip_terms`, also set for all feeds in
   `config/terms.json`). Each story records the feed it came from, so each approval run can tally which feeds are
   worth keeping. When two outlets carry the same story (an agency copy, say), the second is marked `duplicate_of`
   the first and folded into it on approval. Stories nobody decides within 30 days leave the list for
   `data/expired.txt`.
   Every feed was tested from GitHub's servers; some outlets block them (The Indian Express, News18, Firstpost) or no
   longer publish a feed (The Wire), and those are listed as disabled with the reason. Each run's log shows every feed
   as `ok` or `FAIL`.

   A scheduled GitHub Action does this every 3 hours (GitHub starts scheduled runs late and sometimes skips them),
   opens a pull request listing what it found and, once validate and a test build have passed, merges it: that only
   adds stories to the waiting list. If GitHub refuses the merge, the pull request stays open for a person, and later
   runs add to it, keeping the stories it already holds, instead of opening another. If the AI model cannot start,
   the stories still go to review and are drafted on a later run.
2. **Review.** Twice a week (Monday and Thursday evenings, India time) a scheduled Claude session reviews everything
   waiting and opens one approval pull request: stories approved into movements, one-off protests filed as other
   protests, the rest rejected or left waiting. `docs/approval-run.md` is its checklist, and it works the same by
   hand: `python -m andolan curate pending` lists the waiting stories, and `python -m andolan curate apply
   decisions.json` carries out a whole review at once, checking everything before it writes anything. The editor
   merges the pull request; nothing is published until then. Single stories can still be handled one at a time:
   - `python -m andolan curate promote <id> --movement <movement-id> --summary "Two sentences in your own words." --read`
   - `python -m andolan curate reject <id> --reason "not about a protest"`
   - `python -m andolan curate add --url ... --outlet ... --date ... --movement ... --summary ...` for articles found by hand
   - `python -m andolan curate new-movement <id>` when a story belongs to a protest we do not track yet. It writes a stub; fill in every TODO.
   - `python -m andolan curate tidy` removes inbox stories that are already published. This happens when the collector's
     pull request is merged after one that approved some of its stories; the collector also tidies before every run.
3. **Merge.** CI runs `validate` and the tests. Merging to `main` rebuilds and publishes the site. `validate` also
   prints notes that do not block publishing: inbox stories already published or without a date, and movements marked
   ended that have a later report.
4. **Archive.** `python -m andolan archive` asks the Internet Archive for a saved copy of each report, so links survive link rot.

Active / Quiet / Ended is worked out when the site is built: **Active** if the movement has a report in the last 21
days (`active_days` in `config/site.json`), **Quiet** otherwise, **Ended** only when you set `ended` on the movement.
The page works these out again in the reader's browser each day, together with which protest leads the news, using
the same rules as the build (`refreshToday` in `site_src/app.js` mirrors `status_for` and `coverage.py`). So the
labels stay current even when no one has pushed for weeks.

**Dates are Indian dates.** Articles are filed by the day they were published in India (IST), and "today" in the
build, the validator and the browser is the date in India, so a story published at 1 am IST is not filed a day early.

## The site

`python -m andolan build` writes one page, `site/index.html`, with the whole dataset and the map embedded in it.
`site_src/app.js` renders every view from that data, so no server is needed:

- **The landing, told as you scroll.** First a masthead on its own: the date of the latest report, the name Andolan
  Index fitted to the full width of the page, and what the site does. Scroll, and the masthead fades as the map of India
  rises into the middle of the screen and its border
  draws itself. These movements follow the scroll position exactly, so scrolling back reverses them, and they work the
  same inside an embedded frame. Scroll again, and the map moves to the right, the protests appear on it as points,
  and the hot news comes up beside it (the protest leading the news this week, see below): the lead protest's main article, how many outlets and reports covered it this week against the week
  before, its reports a day over two weeks, and the newest from the other active protests. News cards pop up at the
  places the reports name; pointing at a point shows its newest report. Further down: why the lead protest is
  happening (the map zooms in), everything in the news this week ranked by coverage, quiet movements and the archive.
  Every line of copy is generated from the data. On phones the map pins to the top half and the text scrolls beneath it.
- **The ledger.** Every movement on one shared time axis (6 weeks, 6 months or all time), filterable by status,
  issue, state and search.
- **A page per movement.** Its timeline, where it stands (how it ended, once it has), its key moments, what it is
  about, who leads it, its demands, a chart of its reports a day, week or month, every report grouped by month, a
  small map, related movements, a feed to follow it, a link to suggest a correction, and a "Cite this page" link.
- **Other protests.** One-off protests that are not part of a movement, one line each with the outlets that reported
  them: the last 30 days on the front page, the rest month by month on request.
- **Regions and search.** The map's last step and the movements list can be narrowed to a region (`config/regions.json`:
  the Northeast, Jammu and Kashmir and Ladakh, North, East, Central, West, South). The search box also searches every
  report's summary and every other protest.
- **Grouped points.** Where several movements share a place, the map shows how many.
- **The week in protests.** A plain page for every week (`week/<year>-W<week>.html`), with each movement's reports
  that week and the other protests, linked from one to the next.
- **Feeds.** `feed.xml` has the newest reports and other protests; `m/<id>.xml` has one movement's reports.
- **Link previews.** Each movement page names its own 1200 x 630 image (`share/<id>.png`), which WhatsApp, X and others
  show when the link is shared: its name, places and start beside the map. `python -m andolan share` makes them (it
  needs Pillow; cairocffi draws smoother maps). Approval runs remake them and commit the result, because the site
  build uses only the Python standard library. The fonts are the site's own, bundled in `andolan/fonts` (SIL Open
  Font License).

The front page carries a trimmed copy of the data: each movement's newest reports and the last few weeks, which is
all the landing and the ledger need. A movement page loads the rest from `data/m/<id>.json` when it opens.
`data/briefs.json`, `data/briefs.csv` and `data/search.json` hold the other protests and the search index.

### Which protest leads

`andolan/coverage.py` decides it every time the site is built (at least daily):

- The lead is the movement the most **different outlets** reported on in the past 7 days. Ties go to more reports in
  that window, then to the most recent report. Copies of an agency story count once: `ThePrint (PTI)` counts as PTI,
  so a PTI story carried by five papers is one source, not five.
- Only journalism counts: `news`, `opinion`, `explainer`, `fact-check` and `roundup`. Reference pages, archive links
  and background pages are not coverage.
- The **lead article** is the newest report in the window. On a tie for the day, a full read beats headline only, news
  beats commentary, and a report of detentions, injuries, deaths, shutdowns or court orders beats one without.
- Approved reports only. Stories waiting for review never move the lead.
- If nothing has been reported in the window, the page leads with the most recently reported movement that has not
  ended and labels it "Latest on the record" instead of "Leading the news".

Change `WINDOW_DAYS` in that file to look further back. The rule is also explained on the site's "How this works" page.

Each movement also gets a permanent URL, `m/<id>.html`. It opens the movement in the app, and lists the reports as
plain HTML for search engines and browsers without JavaScript.

The design lives in `site_src/style.css`, and its rules are written at the top of that file. In short: one frame with
fluid gutters, so the logo, the masthead, every section title and the timeline start on the same left edge, and links,
numbers and secondary actions end on the same right edge; the masthead is the one loud element; Big Shoulders Display
for headlines, Big Shoulders Text for numbers and dates, Mukta for words (including Hindi); colour only marks the lead,
today, status and actions. Below the story come the explainers, the timeline, the stories waiting for review (after the
verified material, not before it), other archives and a dark footer.

## The map

`site_src/india-map.json` holds the state outlines as ready-to-draw SVG paths, plus the three numbers needed to place
a latitude and longitude on them. It is built from DataMeet's state boundaries
([datameet/maps](https://github.com/datameet/maps/tree/master/States), CC BY 4.0), which follow the official boundary
of India as published by the Survey of India: all of Jammu and Kashmir and Ladakh, including Gilgit-Baltistan and
Aksai Chin, and all of Arunachal Pradesh. Keep the attribution in the footer if you change the design.

To rebuild it (only needed if boundaries change):

```bash
cd tools && npm install
# download Admin2.shp, .dbf, .shx and .prj from datameet/maps/States into one folder, then:
node make_map.mjs path/to/Admin2.shp ../site_src/india-map.json
```

The tool refuses to write the file unless Gilgit, Hunza, Skardu, Aksai Chin and the Shaksgam Valley fall inside
Ladakh, Muzaffarabad and Srinagar inside Jammu and Kashmir, and Tawang inside Arunachal Pradesh, and unless the
browser's projection formula matches d3's to within 0.01 px.

Pins come from each movement's `locations` (name, latitude, longitude). Add one point per city or site.

## Data model

A **movement** has: `id` (permanent slug and page URL), `name`, `short_name` (for the map), `aliases`, `keywords`,
`cause`, `states`, `places`, `locations` (points for the map), `started` (`YYYY-MM-DD` or `YYYY-MM`), optional `ended`,
`about`, `demands`, and `context`: a background explainer with a `question` ("What is the SIR, and what does it
change?"), a `short` answer for the landing page, `explainer` paragraphs, `impact` points and the `sources` it was
written from. The explainer appears at the end of the movement's page and in the landing page gallery. Attribute every
contested figure or claim to whoever made it, and list only sources you have actually read.

Optional movement fields: `organisers` (unions, groups or leaders running it), `outcome` (`status`: demands met,
partly met, not met, called off or unresolved; a `date`; a sentence of `text`), `timeline` (key moments, oldest first,
each with a `date`, `text` and optionally the `report` it comes from) and `related` (ids of related movements).

A **report** has: `id`, `movement`, `date`, `outlet`, `kind` (news, explainer, opinion, reference, fact-check, archive,
background, roundup), `url`, `archive_url`, `summary`, `read`, `added`, and optionally `quote` (a short exact quote
from the article), `place`, `lang` (the article's language, when not English) and `also_in` (other outlets that
carried the same story).

An **other protest** (`schema/brief.schema.json`) has: `id`, `date`, `headline` (one line in our words), `place`,
`states`, optional `location`, `cause`, `sources` (each outlet's report, with its date), optional `movement` (a
related one), `drafted_by` and `added`.

A waiting story also records the `feed` it came from, `expires` (the day it leaves the list) and, for a copy,
`duplicate_of`.

- One article may be filed under several movements (a labour roundup, for instance), once each. Each filing has its own summary.
- `read` is `true` only if the full article was read when the summary was written. Otherwise the site shows a
  "headline only" flag and the summary should be treated as provisional.

## Editorial rules

- Write summaries in your own words, one or two sentences. Never paste article text or feed snippets (copyright, and summaries are the value we add).
- Attribute contested claims: casualty figures, crowd sizes, who started a clash. Say who said it.
- Name organisations, office-holders and public leaders. Do not name private individuals who were detained or injured
  unless they have spoken publicly, and never publish addresses or other personal details.
- File fact-checks as reports on the movement they concern; they are how misattributed videos get caught.
- Corrections: fix the file, say what changed in the pull request, keep the `id`.

## Put it online

The main address is **https://andolanindex.vercel.app** (`base_url` in `config/site.json`). Every page names it as
the original (canonical link), citations link to it, and `sitemap.xml` and `robots.txt` are written for it. Change
`base_url` if you move to your own domain.

**Vercel** (main). Import the repository; `vercel.json` sets everything: no framework, build command
`python3 -m andolan build`, output folder `site`. Vercel rebuilds on every push to `main` and builds a preview for
every pull request.

**GitHub Pages** (optional copy). The deploy workflow also publishes to Pages. It keeps `base_url`, so search
engines treat the Vercel address as the original. Unlike Vercel, its waiting list also includes the headlines in the
collector's open review pull request, minus any an editor has since approved or rejected. To turn it off, disable the
workflow.

Either way:

1. **Settings > Actions > General > Workflow permissions:** tick "Allow GitHub Actions to create and approve pull
   requests". The collector merges its own pull request, so a rule on `main` must let it: requiring pull requests is
   fine; requiring a person's approval or a check from another workflow is not (its pull request would then wait for
   you, as before).
2. Set `repo_url` in `config/site.json` for the "Source and corrections" and GitHub links.
3. Run **Actions > Collect new stories** once by hand and read the log. Feeds that fail are listed there.

## Tuning

- **Feeds.** `config/feeds.json`. Run `python -m andolan collect --check-feeds` on a machine with internet access, or
  read the collector's log, which shows every feed as `ok` or `FAIL`. Two feeds added in December 2026 (Daily
  Excelsior, The Arunachal Times) had not yet been tested from GitHub's servers. The feed table in each approval pull
  request shows which feeds bring protests and which bring noise.
- **Noise.** `skip_terms` in `config/terms.json` (for every feed) and `skip_terms` or `skip_url_parts` on a feed skip
  stories by headline or by section of the outlet's site. `inbox_expiry_days` sets how long a story may wait.
- **What counts as a protest story.** `config/terms.json`. ASCII terms match from the start of a word (`protest` finds
  `protesters`); a leading `=` means exact, case-sensitive (`=SIR`, so "sirens" does not match).
- **Which movement.** Each keyword hit on a movement scores 1, each alias hit scores 2; the best movement wins if it
  reaches `min_score` (2). Everything else lands in the inbox as unsorted, with other possible movements listed.
  Two movements can share keywords (farmers' unions joined the anti-SIR protests), so check suggestions.

## Known limits

- Matching is keyword-based. It will miss stories that use unfamiliar words and will sometimes suggest the wrong movement. That is why a person approves everything.
- Only a few Hindi terms are included and no regional-language feeds are configured. Coverage outside English-language national outlets will be thin until you add feeds and terms.
- The Internet Archive step has been tested against mocked responses only.
- Google News feeds are disabled by default because their links are redirects, not article URLs.

## Licence

Code: MIT (`LICENSE`). Data: CC BY 4.0 (`data/LICENSE.md`). Change either if you prefer something else.
Map boundaries: DataMeet India community, CC BY 4.0.

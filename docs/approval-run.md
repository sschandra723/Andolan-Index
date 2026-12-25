# The approval run

The collector adds stories to the waiting list (`data/inbox/`) every three hours. Nothing reaches the archive until
it is approved. Twice a week, on Monday and Thursday evenings (India time), a scheduled Claude session reviews
everything waiting and opens **one approval pull request**. The editor reads it and merges it; merging publishes.
The run never merges its own pull request.

The same steps work by hand, or when you ask Claude to "approve the waiting stories" at any other time.

## 1. Get the repository

```bash
git clone https://github.com/sschandra723/Andolan-Index.git && cd Andolan-Index   # or, in an existing clone:
git fetch origin && git checkout main && git reset --hard origin/main
pip install -r requirements.txt pillow cairocffi pytest
git checkout -b approve-$(TZ=Asia/Kolkata date +%Y-%m-%d)
```

In a Claude session that does not have the repository yet, attach `sschandra723/Andolan-Index` with push access
first. Use the GitHub CLI (`gh`) for pull requests and issues.

Before reviewing, check two things on GitHub:

- **An approval pull request is already open** (title starting "Approve stories"). Do not open a second one. Say
  so in the run's report and stop: the editor has not merged the last one yet, and a second would decide the same
  stories again.
- **The collector's pull request "Add new stories to the waiting list" is open.** It normally merges itself; if it
  is open, GitHub refused. Its stories are not on `main`, so this run does not see them. Mention it in the pull
  request so the editor can merge it.

## 2. Clear out what has waited too long

```bash
python -m andolan curate expire
```

Stories waiting more than 30 days (`inbox_expiry_days` in `config/terms.json`) leave the list. Their links go to
`data/expired.txt`, so they are never collected again. That is not a judgement on them; the collector does the same
on every run.

## 3. Read the waiting list

```bash
python -m andolan curate pending            # newest first, with the quotes the AI step checked
python -m andolan curate pending --json     # the same, for working through it in code
```

For each story you get the headline, outlet, date, the collector's or AI's guess at the movement, `duplicate_of`
when it is another outlet's copy of a story already waiting, and up to three quotes from the article that the AI step
checked against its text. When the headline and quotes do not settle what happened, open the article. Set `read` to
`true` only for articles you read in full during this run.

Also read the open issues titled "Suggest:" and "Correction:" (from the site's forms). Act on the ones that come with
a source you can check: add the report with `curate add`, fix the file, or add the protest as an other protest. Link
each one from the pull request, and write "Closes #n" only when it is fully dealt with.

## 4. Decide every story

Each story gets exactly one decision. The rules:

- **Approve it into a movement** when it reports a protest that belongs to a movement on the site: the same people,
  the same demand, the same campaign. Fact-checks and explainers about the movement count too (`kind`).
- **Start a new movement** when a protest has been reported by at least two outlets, or on several days, and is
  likely to continue: a strike, a sit-in, an agitation with named organisers and a demand. Write every field from
  articles you have read: `about`, `demands`, `places`, `locations` (latitude and longitude of each site), `started`,
  `cause`, `states`, keywords and aliases the collector can match, and a `context` explainer whose `sources` you have
  actually read. Attribute every contested figure or claim.
- **File it as an other protest** (a brief) when it is a one-off: a single march, gherao, bandh or sit-in in India
  that a news outlet reported and that does not belong to a movement. Write one line in your own words that says who
  protested, where, and about what, and give `place`, `states`, `cause` and, if you know it, `location`. Put several
  outlets' reports of the same protest in one brief.
- **Reject it** when it is not about a protest in India: sport, business, crime, courts and politics with no protest
  in them; events abroad; a government "lodging a protest" with another; round-ups of unrelated items; listings,
  quizzes and horoscopes. Give a short reason. Rejected links are never collected again.
- **Leave it waiting** when you cannot tell yet, for example a protest announced but not yet held. It expires after
  30 days if no later run decides it.

When a story changes what we know about a movement, update the movement too (`movement_updates`):

- `ended` (a date) when the protest was called off or the demand met, with an `outcome`: `status` (`demands met`,
  `partly met`, `not met`, `called off` or `unresolved`), `date` and a sentence of `text` that attributes the claim;
- `timeline`: the key moments, oldest first, each `{date, text}` tied to a report id when there is one;
- `organisers`: the unions, groups or leaders named as running it.

Summaries are one or two sentences in your own words. Say who said what when it is contested (casualty figures, crowd
sizes, who started a clash). Do not name private individuals who were detained or hurt unless they have spoken
publicly. Never paste article text; `quote` is optional and must be a short exact quote from an article you read.

## 5. Write the decisions file and apply it

Write one JSON file (anywhere outside `data/`, for example `/tmp/decisions.json`). The values below are only an
example:

```json
{
  "approve": [
    {"id": "1a2b3c4d5e", "movement": "karnataka-anganwadi-protest-2026",
     "summary": "Anganwadi workers marched to the Belagavi session venue; the union says the promised pay rise has not been paid.",
     "place": "Belagavi", "read": true, "also": ["6f7e8d9c0b"]}
  ],
  "briefs": [
    {"ids": ["0a1b2c3d4e"], "headline": "Fish vendors at Mumbai's CSMT market staged a sit-in against being moved to a new site",
     "place": "Mumbai", "states": ["Maharashtra"], "cause": "Labour", "location": {"lat": 18.94, "lon": 72.835}}
  ],
  "reject": {"9f8e7d6c5b": "Sports story, not a protest"},
  "expire": [],
  "new_movements": [],
  "movement_updates": {
    "nishad-reservation-2026": {"ended": "2026-12-20",
      "outcome": {"status": "called off", "date": "2026-12-20", "text": "The party called off its agitation after talks with the state government, according to its leaders."}}
  }
}
```

- `approve`: `id`, `movement` and `summary` are required. Optional: `kind` (default `news`), `place`, `quote`, `lang`
  (the article's language code, when not English), `date` and `outlet` (to correct the collector's), `read`, and
  `also`, other waiting stories that are the same report from another outlet. Copies the collector already marked
  with `duplicate_of` are folded in on their own and listed on the report as "also in".
- `briefs`: `ids`, `headline`, `place`, `states` and `cause` (one of the causes in `schema/movement.schema.json`:
  Elections, Labour, Exams, Agriculture, Autonomy, Environment, Rights, Land, Other) are required. Optional: `location`, `date` (defaults
  to the earliest story's), `movement` (a related movement), and `outlets` to correct an outlet name for one story.
- `reject`: story id to reason. A rejected story takes the copies marked as its duplicates with it.
- `new_movements`: complete movement objects (see `schema/movement.schema.json`). `movement_updates`: movement id to
  the fields to change; `null` deletes a field, and `context` is merged into the existing explainer.
- `drafted_by` (top level, default `"ai"`) labels the reports "AI-drafted, editor-approved" on the site.

```bash
python -m andolan curate apply /tmp/decisions.json --check   # checks everything, writes nothing
python -m andolan curate apply /tmp/decisions.json           # writes it all, removes the decided stories
```

Everything is checked before anything is written, so a mistake leaves the data as it was: fix the file and run it
again. The run writes a log to `data/decisions/<date>.json` with every decision, the counts and how each feed's
stories were decided.

## 6. Check, make the preview images, and open the pull request

```bash
python -m andolan validate
python -m pytest -q
python -m andolan build
python -m andolan share        # images for new or changed movements; unchanged ones are left alone
git add data site_src/share
git commit -m "Approve stories from <first date> to <last date>"
git push -u origin HEAD
```

Open the pull request against `main`, titled **"Approve stories from 18–25 Dec"** (the dates of the stories it
decides). In its description:

1. One sentence: merging publishes these reports and other protests; nothing else changes.
2. The counts from `curate apply`: approved (and copies folded in), new movements, other protests, rejected, expired,
   still waiting.
3. New movements and changes to existing ones (ended, outcome), each with the reports behind it.
4. The other protests, one line each.
5. A table of feeds from the log (approved, other protest, rejected, expired), so noisy feeds show up.
6. The issues it dealt with, and anything the editor should look at: stories left waiting and why, a collector pull
   request that did not merge itself.

End commit messages and the description with the attribution lines your session gives you. Vercel builds a preview
of every pull request; check that it built and link it.

## If something goes wrong

- **`curate apply` stops with an error.** Nothing was written. The message names the story or movement; fix the
  decisions file and run it again.
- **`validate` fails after applying.** Fix the file it names (a movement field, usually), or `git checkout data` and
  apply a corrected decisions file.
- **There is nothing to decide.** Do not open a pull request; say so in the run's report.
- **The run cannot push or open the pull request.** Say so in the run's report, with the branch name, and keep the
  decisions file in the report so the work is not lost.

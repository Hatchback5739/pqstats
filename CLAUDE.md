# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

A static dashboard (served at pqstats.co.uk, per `CNAME`) tracking how promptly UK government departments answer written parliamentary questions (WPQs). There is no package manifest, linter or test suite: just static HTML pages sharing `assets/app.js` and `assets/style.css`, Python data scripts, and JSON data committed to the repo.

## Commands

```powershell
# Serve locally (pages use fetch(), so opening them via file:// won't work)
python -m http.server 8000

# Data scripts: run from the repo root (paths are relative); only dependency is requests
pip install requests
python fetch_bank_holidays.py
python fetch_members.py
$env:DAYS_BACK = "7"; python fetch_data.py   # default 30; 365 for a backfill
python build_site_data.py                      # no network; rerun after any data, config.json or rule change
```

The fetch scripts call live APIs and overwrite the tracked files in `data/`. Don't commit those changes unless a data refresh is intended.

## Architecture

Data flows one way: public APIs → fetch scripts run by GitHub Actions → `data/*.json` → `build_site_data.py` → `data/site/*.json` → the pages. Everything in `data/` is committed by `github-actions[bot]`. Pages load only `data/site/`, never the raw files.

| Script | Schedule (UTC) | Output |
| --- | --- | --- |
| `fetch_data.py` | daily 02:00 (last 7 days; 30 on Sundays) | `questions/YYYY.json`, and adds to `members.json` |
| `fetch_members.py` | daily 04:00 | `members.json` |
| `fetch_bank_holidays.py` | 1 Jan and 1 Jul | `bank_holidays.json` (England and Wales dates) |

Each workflow runs `build_site_data.py` after its fetch. All three also support manual dispatch; the data workflow takes a `days_back` input. Because the bot pushes to the same branch, pull before starting work.

### Data updates (`fetch_data.py`)

- `store.py` reads and writes the raw questions, split into one file per year tabled because GitHub rejects files over 100 MB. It is an upsert keyed on question `id`: answered questions from the last `DAYS_BACK` days, then all currently unanswered ones. Rows are never deleted; ones Parliament no longer lists as open are flagged `lapsed`.
- Rows are only refreshed when refetched. Adding or changing a field in `simplify()` therefore needs a backfill run to reach older rows (a large `DAYS_BACK`, or `TABLED_FROM`/`TABLED_TO` to go by date tabled, which also finds questions never answered), so don't assume every key is present.
- `fetch_pages` raises if it reaches `max_pages` (500 rows per page), which is why answered questions are fetched in 31-day chunks.
- The questions API sometimes returns 500s for several minutes. `get_page` waits these out (`PAGE_RETRY_WAITS`), but not 4xx errors such as rate limits, which more requests would prolong. A run that still fails commits nothing, and the next one covers the gap.
- Only year files with changes are rewritten: `upsert` and `mark_lapsed` add to `changed_years`, so any new code that alters a row must too.
- Member names and parties are copied into each question row at fetch time, with `members.json` as the lookup cache and the Members API as fallback.

### Members (`fetch_members.py`)

- parliament.uk rate-limits by IP across all its APIs, and a breach blocks everything for about an hour. Don't loop over members making API calls. The script does a limited number of per-member lookups per run (`LOOKUP_BUDGET`), caches them (`posts`, `last_asked`, with `*_checked` dates) and saves progress if limited.
- The GovernmentPosts endpoint lists only Cabinet-level posts, so junior ministers and people who left office are found through each member's Biography.

### Rules (`build_site_data.py`, `config.json`)

- All due-date and on-time rules are in `due_date()` and `is_on_time()`. A holding answer to a named day question counts as late. If a rule changes, update `about.html` too, which describes them to readers.
- `config.json` holds `session_start` and `last_session_start`, which must be updated for each new parliamentary session, and `successors`, which links replaced departments to new ones by ID. Departments are identified by ID, as names change.
- `office` marks anyone who was a minister, Speaker or deputy during the session; they are left out of every table of who asks most or least.
- Unanswered questions have no minister in Parliament's data, so a minister's calendar shows their recent departments' questions.
- Questions for the site are split into `questions.json` (this session, plus anything open), `archive.json` (last session) and `history.json` (older); the last two load only when the chosen dates need them. All are columnar to keep them small: `t` tabled, `a` answered, `u` due (days since `meta.epoch`), `d` department, `m` minister, `p` asking member, `f` bit flags.

- `summary.json` (totals by department, with a comparison to the same point last session) and `monthly_depts.json` / `monthly_ministers.json` (rows of `[month, session, answered, on time]`; month is year × 12 + month − 1, session is 0 older, 1 last, 2 current) save pages from loading every question. Only custom dates that split a month need the full files (`loadMonths`).

### Front end (`assets/app.js`)

- Each page sets `<body data-page>`, which selects a function in `pages`. The header, navigation and footer are injected by `layout()`.
- Departments and ministers are measured by answered date, members by tabled date, except the overview page's member table, which uses answered date.
- Favourites are department IDs in `localStorage`.
- Escape data with `esc()` before putting it in HTML.
- Shortened tables show `TOP` rows. `table()` makes every table sortable and downloadable: give each column a value function (4th item), and each table on a page its own caption. Sorting reorders only the rows shown.
- Filters are kept in the address with `setParams()`; defaults are left out.
- Colours are CSS variables using `light-dark()`. Charts read them with `colourOf()` and must be added to `redraws` to follow a theme change.
- FullCalendar and Chart.js load from a CDN, only on the pages that use them. The department chart is dual-axis at the owner's request.

The raw question files are tens of MB: inspect them with a Python one-liner rather than reading or grepping them.

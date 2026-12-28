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
| `fetch_data.py` | daily 02:00 | `questions.json`, and adds to `members.json` |
| `fetch_members.py` | daily 04:00 | `members.json` |
| `fetch_bank_holidays.py` | 1 Jan and 1 Jul | `bank_holidays.json` (England and Wales dates) |

Each workflow runs `build_site_data.py` after its fetch. All three also support manual dispatch; the data workflow takes a `days_back` input. Because the bot pushes to the same branch, pull before starting work.

### Data updates (`fetch_data.py`)

- `questions.json` is an upsert keyed on question `id`: answered questions from the last `DAYS_BACK` days, then all currently unanswered ones. Rows are never deleted; ones Parliament no longer lists as open are flagged `lapsed`.
- Rows are only refreshed when refetched. Adding or changing a field in `simplify()` therefore needs a backfill run with a large `DAYS_BACK` to reach older rows, so don't assume every key is present.
- `fetch_pages` raises if it reaches `max_pages` (500 rows per page), which is why answered questions are fetched in 30-day chunks.
- Member names and parties are copied into each question row at fetch time, with `members.json` as the lookup cache and the Members API as fallback.

### Members (`fetch_members.py`)

- parliament.uk rate-limits by IP across all its APIs, and a breach blocks everything for about an hour. Don't loop over members making API calls. The script does a limited number of per-member lookups per run (`LOOKUP_BUDGET`), caches them (`posts`, `last_asked`, with `*_checked` dates) and saves progress if limited.
- The GovernmentPosts endpoint lists only Cabinet-level posts, so junior ministers and people who left office are found through each member's Biography.

### Rules (`build_site_data.py`, `config.json`)

- All due-date and on-time rules are in `due_date()` and `is_on_time()`. A holding answer to a named day question counts as late. If a rule changes, update `about.html` too, which describes them to readers.
- `config.json` holds `session_start`, which must be updated for each new parliamentary session, and `successors`, which links replaced departments to new ones by ID. Departments are identified by ID, as names change.
- `office` marks anyone who was a minister, Speaker or deputy during the session; they are left out of member rankings.
- `data/site/questions.json` is columnar to keep it small: `t` tabled, `a` answered, `u` due (days since `meta.epoch`), `d` department, `m` minister, `p` asking member, `f` bit flags.

### Front end (`assets/app.js`)

- Each page sets `<body data-page>`, which selects a function in `pages`. The header, navigation and footer are injected by `layout()`.
- Departments and ministers are measured by answered date, members by tabled date, except the overview page's member table, which uses answered date.
- Favourites are department IDs in `localStorage`.
- Escape data with `esc()` before putting it in HTML.
- FullCalendar loads from a CDN on the overview page only.

`data/questions.json` is a single-line file of over 30 MB: inspect it with a Python one-liner rather than reading or grepping it.

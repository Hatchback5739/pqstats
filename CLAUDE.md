# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

A static dashboard (served at pqstats.co.uk, per `CNAME`) tracking how promptly UK government departments answer written parliamentary questions (WPQs). There is no build step, package manifest, linter or test suite: just `index.html`, three Python fetch scripts, and JSON data committed to the repo.

## Commands

```powershell
# Serve locally (index.html uses fetch(), so opening it via file:// won't work)
python -m http.server 8000

# Data scripts: run from the repo root (paths are relative); only dependency is requests
pip install requests
python fetch_bank_holidays.py
python fetch_members.py
$env:DAYS_BACK = "7"; python fetch_data.py   # default 30; 365 for a backfill
```

The fetch scripts call live APIs and overwrite the tracked files in `data/`. Don't commit those changes unless a data refresh is intended.

## Architecture

Data flows one way: public APIs → Python scripts run by GitHub Actions → `data/*.json` committed to the repo by `github-actions[bot]` → `index.html` fetches the JSON and computes everything client-side. All timeliness logic lives in the browser; the scripts only fetch and flatten.

| Script | Schedule (UTC) | Output |
| --- | --- | --- |
| `fetch_data.py` | daily 02:00 | `questions.json`, and adds to `members.json` |
| `fetch_members.py` | monthly, 1st | `members.json` (full rebuild) |
| `fetch_bank_holidays.py` | 1 Jan and 1 Jul | `bank_holidays.json` (England and Wales dates) |

All three workflows also support manual dispatch; the data workflow takes a `days_back` input. Because the bot pushes to the same branch, pull before starting work.

### Data updates (`fetch_data.py`)

- `questions.json` is an upsert keyed on question `id`: answered questions from the last `DAYS_BACK` days, then all currently unanswered ones. Rows are never deleted.
- Rows are only refreshed when refetched. Adding or changing a field in `simplify()` therefore needs a backfill run with a large `DAYS_BACK` to reach older rows. Existing rows already differ in shape (e.g. some lack `withdrawn`), so don't assume every key is present.
- `fetch_pages` stops silently at `max_pages` (100 rows per page), which is why answered questions are fetched in 30-day chunks.
- Member names and parties are copied into each question row at fetch time. `members.json` is a lookup cache for the script, with the Members API as fallback; the front end never reads it. Values are `{name, party}`; `get_member_info` treats any other shape as a cache miss.

### Front end (`index.html`)

- On load, questions from `EXCLUDED_DEPTS` are dropped (exact match on department name) and each remaining question gets a computed `_due` date. `render()` then rebuilds the chart, tables and calendar on every filter change.
- `getDueDate()` holds the core business rules:
  - Commons named day: Parliament's `for_answer` date.
  - Lords: `for_answer`, else tabled + 10 working days.
  - Commons ordinary: `for_answer` + 4 working days, else tabled + 5 working days.
- `isOnTime()` counts a holding answer to a named day question as late.
- The date range filters on **answered** date, including for the MP table. The calendar ignores the date range and shows all unanswered questions.
- `SESSION_START` is hardcoded and must be updated for each new parliamentary session.
- Dates are `YYYY-MM-DD` strings compared lexically; date arithmetic is done in UTC.
- Chart.js and FullCalendar load from a CDN.

`data/questions.json` is a single-line file of over 30 MB: inspect it with a Python one-liner rather than reading or grepping it.

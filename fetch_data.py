import json
import os
import time
from datetime import date, datetime, timedelta, timezone
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import store

API_URL = "https://questions-statements-api.parliament.uk/api/writtenquestions/questions"
MEMBERS_API_URL = "https://members-api.parliament.uk/api/Members"

MEMBERS_CACHE_PATH = "data/members.json"

# Seconds to wait before trying a page again once the session's own quick retries (about
# a minute's worth) have failed, so a short outage at Parliament doesn't end the run
PAGE_RETRY_WAITS = (60, 180, 300)


def build_session():
    session = requests.Session()
    retry = Retry(
        total=5,
        backoff_factor=2,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
        # A rate-limited API can ask for an hour's wait; fail instead of hanging.
        respect_retry_after_header=False,
        # Return the last bad response, so callers can see its status code
        raise_on_status=False,
    )
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def load_party_cache():
    """Loads members.json as (members_dict, last_updated_str)."""
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if not os.path.exists(MEMBERS_CACHE_PATH):
        return {}, today_str

    try:
        with open(MEMBERS_CACHE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}, today_str

    if "members" in data and "last_updated" in data:
        return data["members"], data["last_updated"]

    return data, today_str


def save_party_cache(cache, last_updated):
    """Saves members.json with its refresh timestamp."""
    payload = {
        "last_updated": last_updated,
        "members": cache,
    }
    with open(MEMBERS_CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"))


def get_member_info(session, member_id, party_cache):
    """Returns (name, party) for a member ID using members.json (or Members API fallback)."""
    if not member_id:
        return "Unknown", "Unknown"

    key = str(member_id)
    cached = party_cache.get(key)

    # Support {"name", "party"} format
    if isinstance(cached, dict) and cached.get("name"):
        return cached.get("name", "Unknown"), cached.get("party", "Unknown")

    try:
        r = session.get(f"{MEMBERS_API_URL}/{member_id}", timeout=20)
        if r.status_code == 200:
            val = r.json().get("value", {})
            latest = val.get("latestParty") or {}
            info = {
                "name": val.get("nameDisplayAs") or "Unknown",
                "party": latest.get("name") or "Unknown",
            }
            party_cache[key] = info
            return info["name"], info["party"]
    except requests.RequestException:
        pass

    return "Unknown", "Unknown"


def get_page(session, params):
    """Gets one page of questions, waiting out server errors and dropped connections."""
    for wait in (*PAGE_RETRY_WAITS, None):
        try:
            r = session.get(API_URL, params=params, timeout=60)
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            # A 4xx won't fix itself, and retrying a rate limit (429) prolongs it
            refused = e.response is not None and e.response.status_code < 500
            if refused or wait is None:
                raise
            print(f"Page at skip={params['skip']} failed ({e}); trying again in {wait}s", flush=True)
            time.sleep(wait)


def fetch_pages(session, params, max_pages=100):
    items = []
    take = 500  # The API accepts up to 500 rows per page
    for page in range(max_pages):
        p = {**params, "take": take, "skip": page * take}
        time.sleep(1)  # Parliament blocks an IP address that asks too often
        r = get_page(session, p)

        results = r.json().get("results", [])
        if not results:
            break
        items.extend(results)
        if len(results) < take:
            break
    else:
        raise RuntimeError(f"More than {max_pages} pages for {params}; results would be truncated")
    return items


def simplify(session, item, party_cache):
    v = item.get("value", {})
    asking_id = v.get("askingMemberId")
    answering_id = v.get("answeringMemberId")

    mp_name, mp_party = get_member_info(session, asking_id, party_cache)
    minister_name, _ = get_member_info(session, answering_id, party_cache) if answering_id else (None, None)

    return {
        "id": v.get("id"),
        "uin": v.get("uin"),
        "house": v.get("house") or "Commons",
        "dept": (v.get("answeringBodyName") or "Unknown").strip(),
        "dept_id": v.get("answeringBodyId"),
        "minister": minister_name,
        "minister_id": answering_id,
        "mp": mp_name,
        "mp_id": asking_id,
        "party": mp_party,
        "heading": v.get("heading"),
        "named": bool(v.get("isNamedDay")),
        "holding": bool(v.get("answerIsHolding")),
        "correction": bool(v.get("answerIsCorrection")),
        "withdrawn": bool(v.get("isWithdrawn")),
        "tabled": (v.get("dateTabled") or "")[:10],
        "for_answer": (v.get("dateForAnswer") or "")[:10] or None,
        "answered": (v.get("dateAnswered") or "")[:10] or None,
    }


def upsert(existing, row, changed_years):
    """Stores a fresh row, keeping known names if a member lookup failed this time.
    Adds the year of anything that changed to changed_years."""
    if not row["id"]:
        return
    old = existing.get(row["id"], {})
    for field in ("mp", "party", "minister"):
        if row[field] == "Unknown" and old.get(field):
            row[field] = old[field]
    if row != old:
        # A corrected tabled date can move a question from one year's file to another
        changed_years.update(store.year_of(r) for r in (old, row) if r)
        existing[row["id"]] = row


def mark_lapsed(existing, open_ids, changed_years):
    """Flags questions we hold as unanswered that Parliament no longer lists as open
    (withdrawn, or fell when a session ended), so they don't show as overdue forever."""
    for row in existing.values():
        if not row["answered"] and row["id"] not in open_ids and not row.get("lapsed"):
            row["lapsed"] = True
            changed_years.add(store.year_of(row))


def save_questions(existing, changed_years):
    store.save_questions(existing, datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), changed_years)
    changed_years.clear()


def month_ranges(start, end):
    """Yields (start_str, end_str) tuples in 31-day chunks, so 30 days back plus today is one chunk."""
    current = start
    while current <= end:
        chunk_end = min(current + timedelta(days=30), end)
        yield current.strftime("%Y-%m-%d"), chunk_end.strftime("%Y-%m-%d")
        current = chunk_end + timedelta(days=1)


def main():
    os.makedirs("data", exist_ok=True)
    session = build_session()

    # Reads DAYS_BACK from GitHub Actions, safely defaulting to 30 if unset or empty
    days_back = int(os.environ.get("DAYS_BACK") or "30")

    existing = store.load_questions()
    changed_years = set()  # files that need rewriting at the next save
    party_cache, cache_last_updated = load_party_cache()

    today = datetime.now(timezone.utc).date()
    # TABLED_FROM / TABLED_TO backfill by date tabled instead, which also picks up
    # questions that were never answered
    tabled_from, tabled_to = os.environ.get("TABLED_FROM"), os.environ.get("TABLED_TO")
    if tabled_from:
        field = "tabledWhen"
        start, end = date.fromisoformat(tabled_from), date.fromisoformat(tabled_to) if tabled_to else today
    else:
        field = "answeredWhen"
        start, end = today - timedelta(days=days_back), today

    for start_date, end_date in month_ranges(start, end):
        print(f"Fetching questions, {field}: {start_date} to {end_date}", flush=True)
        params = {f"{field}From": start_date, f"{field}To": end_date, "sessionStatus": "Any"}
        answered = fetch_pages(session, params, max_pages=100)
        for item in answered:
            row = simplify(session, item, party_cache)
            upsert(existing, row, changed_years)
        save_questions(existing, changed_years)
        save_party_cache(party_cache, cache_last_updated)

    print("Fetching unanswered questions")
    unanswered = fetch_pages(session, {"answered": "Unanswered"}, max_pages=50)
    for item in unanswered:
        row = simplify(session, item, party_cache)
        upsert(existing, row, changed_years)
    if unanswered:
        mark_lapsed(existing, {item.get("value", {}).get("id") for item in unanswered}, changed_years)
    save_questions(existing, changed_years)
    save_party_cache(party_cache, cache_last_updated)


if __name__ == "__main__":
    main()

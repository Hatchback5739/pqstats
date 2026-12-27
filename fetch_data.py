import json
import os
import time
from datetime import datetime, timedelta, timezone
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

API_URL = "https://questions-statements-api.parliament.uk/api/writtenquestions/questions"
MEMBERS_API_URL = "https://members-api.parliament.uk/api/Members"
BANK_HOLIDAYS_URL = "https://www.gov.uk/bank-holidays.json"

QUESTIONS_PATH = "data/questions.json"
MEMBERS_CACHE_PATH = "data/members.json"
BANK_HOLIDAYS_PATH = "data/bank_holidays.json"
CACHE_MAX_AGE_DAYS = 28  # Refresh members.json every 4 weeks


def build_session():
    session = requests.Session()
    retry = Retry(
        total=5,
        backoff_factor=2,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
    )
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def save_bank_holidays(session):
    """Downloads England & Wales bank holidays to data/bank_holidays.json for the frontend."""
    try:
        r = session.get(BANK_HOLIDAYS_URL, timeout=20)
        r.raise_for_status()
        events = r.json().get("england-and-wales", {}).get("events", [])
        dates = sorted({event["date"] for event in events if "date" in event})
        with open(BANK_HOLIDAYS_PATH, "w", encoding="utf-8") as f:
            json.dump(dates, f, separators=(",", ":"))
    except requests.RequestException as e:
        print(f"Warning: could not fetch bank holidays: {e}")
        pass


def load_party_cache():
    """Loads members.json and returns (members_dict, last_updated_str). Resets if >= 28 days old."""
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if not os.path.exists(MEMBERS_CACHE_PATH):
        return {}, today_str

    try:
        with open(MEMBERS_CACHE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}, today_str

    if "members" in data and "last_updated" in data:
        try:
            last_dt = datetime.strptime(data["last_updated"], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            if (datetime.now(timezone.utc) - last_dt).days >= CACHE_MAX_AGE_DAYS:
                return {}, today_str
            return data["members"], data["last_updated"]
        except ValueError:
            return {}, today_str

    return data, today_str


def save_party_cache(cache, last_updated):
    """Saves members.json with its refresh timestamp."""
    payload = {
        "last_updated": last_updated,
        "members": cache,
    }
    with open(MEMBERS_CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"))


def get_party(session, member_obj, party_cache):
    """Gets party name from inline field or Members API (cached in members.json)."""
    if not member_obj:
        return "Unknown"

    party = member_obj.get("party")
    if isinstance(party, dict):
        return party.get("name") or "Unknown"
    if isinstance(party, str) and party.strip():
        return party.strip()

    member_id = member_obj.get("id")
    if not member_id:
        return "Unknown"

    key = str(member_id)
    if key not in party_cache:
        try:
            r = session.get(f"{MEMBERS_API_URL}/{member_id}", timeout=20)
            if r.status_code == 200:
                val = r.json().get("value", {})
                latest = val.get("latestParty") or {}
                party_cache[key] = latest.get("name") or "Unknown"
            else:
                party_cache[key] = "Unknown"
        except requests.RequestException:
            party_cache[key] = "Unknown"

    return party_cache[key]


def fetch_pages(session, params, max_pages=100):
    items = []
    take = 100
    for page in range(max_pages):
        p = {**params, "take": take, "skip": page * take}
        for attempt in range(3):
            try:
                r = session.get(API_URL, params=p, timeout=60)
                r.raise_for_status()
                break
            except (requests.exceptions.ReadTimeout, requests.exceptions.ConnectionError):
                if attempt == 2:
                    raise
                time.sleep(5 * (attempt + 1))

        results = r.json().get("results", [])
        if not results:
            break
        items.extend(results)
        if len(results) < take:
            break
    return items


def simplify(session, item, party_cache):
    v = item.get("value", {})
    asking = v.get("askingMember") or {}
    answering = v.get("answeringMember") or {}

    return {
        "id": v.get("id"),
        "house": v.get("house") or "Commons",
        "dept": v.get("answeringBodyName") or "Unknown",
        "minister": answering.get("name") if answering else None,
        "mp": asking.get("name") or "Unknown",
        "party": get_party(session, asking, party_cache),
        "named": bool(v.get("isNamedDay")),
        "holding": bool(v.get("answerIsHolding")),
        "tabled": (v.get("dateTabled") or "")[:10],
        "for_answer": (v.get("dateForAnswer") or "")[:10] or None,
        "answered": (v.get("dateAnswered") or "")[:10] or None,
    }


def save_questions(existing):
    output = {
        "last_updated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "questions": list(existing.values()),
    }
    with open(QUESTIONS_PATH, "w", encoding="utf-8") as f:
        json.dump(output, f, separators=(",", ":"))


def month_ranges(days_back):
    """Yields (start_str, end_str) tuples in 30-day chunks."""
    end = datetime.now(timezone.utc).date()
    start = end - timedelta(days=days_back)
    current = start
    while current <= end:
        chunk_end = min(current + timedelta(days=29), end)
        yield current.strftime("%Y-%m-%d"), chunk_end.strftime("%Y-%m-%d")
        current = chunk_end + timedelta(days=1)


def main():
    os.makedirs("data", exist_ok=True)
    session = build_session()
    save_bank_holidays(session)

    # Reads DAYS_BACK from GitHub Actions, safely defaulting to 30 if unset or empty
    days_back = int(os.environ.get("DAYS_BACK") or "30")

    existing = {}
    if os.path.exists(QUESTIONS_PATH):
        try:
            with open(QUESTIONS_PATH, "r", encoding="utf-8") as f:
                for row in json.load(f).get("questions", []):
                    existing[row["id"]] = row
        except (json.JSONDecodeError, OSError):
            existing = {}

    party_cache, cache_last_updated = load_party_cache()

    for start_date, end_date in month_ranges(days_back):
        print(f"Fetching answered questions: {start_date} to {end_date}")
        params = {
            "answeredWhenFrom": start_date,
            "answeredWhenTo": end_date,
        }
        answered = fetch_pages(session, params, max_pages=100)
        for item in answered:
            row = simplify(session, item, party_cache)
            if row["id"]:
                existing[row["id"]] = row
        save_questions(existing)
        save_party_cache(party_cache, cache_last_updated)

    print("Fetching unanswered questions")
    unanswered = fetch_pages(session, {"answered": "Unanswered"}, max_pages=50)
    for item in unanswered:
        row = simplify(session, item, party_cache)
        if row["id"]:
            existing[row["id"]] = row
    save_questions(existing)
    save_party_cache(party_cache, cache_last_updated)


if __name__ == "__main__":
    main()

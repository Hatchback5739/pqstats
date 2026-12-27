import json
import os
import time
from datetime import datetime, timedelta
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

API_URL = "https://questions-statements-api.parliament.uk/api/writtenquestions/questions"
MEMBERS_API_URL = "https://members-api.parliament.uk/api/Members"
BANK_HOLIDAYS_URL = "https://www.gov.uk/bank-holidays.json"

QUESTIONS_PATH = "data/questions.json"
MEMBERS_CACHE_PATH = "data/members.json"
CACHE_MAX_AGE_DAYS = 28  # Refresh members.json every 4 weeks




def load_bank_holidays(session):
    """Fetches official England & Wales bank holiday dates as a set of YYYY-MM-DD strings."""
    try:
        r = session.get(BANK_HOLIDAYS_URL, timeout=20)
        r.raise_for_status()
        events = r.json().get("england-and-wales", {}).get("events", [])
        return {event["date"] for event in events if "date" in event}
    except requests.RequestException:
        return set()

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


def add_working_days(start_date_str, working_days, bank_holidays):
    """Adds N working days (Mon-Fri, excluding bank holidays), starting the day after start_date_str."""
    if not start_date_str:
        return None
    try:
        dt = datetime.strptime(start_date_str, "%Y-%m-%d").date()
    except ValueError:
        return None

    added = 0
    while added < working_days:
        dt += timedelta(days=1)  # Starts counting from the day after tabling
        date_str = dt.strftime("%Y-%m-%d")
        if dt.weekday() < 5 and date_str not in bank_holidays:
            added += 1
    return dt.strftime("%Y-%m-%d")


def calculate_due_date(tabled_str, house, is_named_day, date_for_answer_str, bank_holidays):
    """Uses Parliament's chosen dateForAnswer for Named Day; working-day rules otherwise."""
    if is_named_day and date_for_answer_str:
        return date_for_answer_str
    if not tabled_str:
        return None
    if house == "Lords":
        return add_working_days(tabled_str, 10, bank_holidays)
    return add_working_days(tabled_str, 5, bank_holidays)


def load_party_cache():
    """Loads members.json, resetting it if it is older than 28 days."""
    if not os.path.exists(MEMBERS_CACHE_PATH):
        return {}

    try:
        with open(MEMBERS_CACHE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}

    # Support legacy flat dict format or new wrapper format
    if "members" in data and "last_updated" in data:
        try:
            last_dt = datetime.strptime(data["last_updated"], "%Y-%m-%d")
            if (datetime.utcnow() - last_dt).days >= CACHE_MAX_AGE_DAYS:
                return {}
            return data["members"]
        except ValueError:
            return {}

    return data


def save_party_cache(cache):
    """Saves members.json with a timestamp so we know when to refresh it."""
    last_updated = datetime.utcnow().strftime("%Y-%m-%d")
    if os.path.exists(MEMBERS_CACHE_PATH):
        try:
            with open(MEMBERS_CACHE_PATH, "r", encoding="utf-8") as f:
                existing = json.load(f)
            if "last_updated" in existing:
                old_dt = datetime.strptime(existing["last_updated"], "%Y-%m-%d")
                if (datetime.utcnow() - old_dt).days < CACHE_MAX_AGE_DAYS:
                    last_updated = existing["last_updated"]
        except (json.JSONDecodeError, ValueError, OSError):
            pass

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


def simplify(session, item, party_cache, bank_holidays):
    v = item.get("value", {})
    asking = v.get("askingMember") or {}
    answering = v.get("answeringMember") or {}

    house = v.get("house") or "Commons"
    is_named = bool(v.get("isNamedDay"))
    tabled = (v.get("dateTabled") or "")[:10]
    date_for_answer = (v.get("dateForAnswer") or "")[:10] or None
    due = calculate_due_date(tabled, house, is_named, date_for_answer, bank_holidays)

    return {
        "id": v.get("id"),
        "house": house,
        "dept": v.get("answeringBodyName") or "Unknown",
        "minister": answering.get("name") if answering else None,
        "mp": asking.get("name") or "Unknown",
        "party": get_party(session, asking, party_cache),
        "named": is_named,
        "holding": bool(v.get("answerIsHolding")),
        "tabled": tabled,
        "due": due,
        "answered": (v.get("dateAnswered") or "")[:10] or None,
    }


def save_questions(existing):
    output = {
        "last_updated": datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        "questions": list(existing.values()),
    }
    with open(QUESTIONS_PATH, "w", encoding="utf-8") as f:
        json.dump(output, f, separators=(",", ":"))


def main():
    os.makedirs("data", exist_ok=True)
    session = build_session()
    bank_holidays = load_bank_holidays(session)

    existing = {}
    if os.path.exists(QUESTIONS_PATH):
        with open(QUESTIONS_PATH, "r", encoding="utf-8") as f:
            for row in json.load(f).get("questions", []):
                existing[row["id"]] = row

    party_cache = load_party_cache()

    since = (datetime.utcnow() - timedelta(days=30)).strftime("%Y-%m-%d")

    answered = fetch_pages(session, {"answeredWhenFrom": since}, max_pages=100)
    for item in answered:
        row = simplify(session, item, party_cache, bank_holidays)
        if row["id"]:
            existing[row["id"]] = row
    save_questions(existing)
    save_party_cache(party_cache)

    unanswered = fetch_pages(session, {"answered": "Unanswered"}, max_pages=50)
    for item in unanswered:
        row = simplify(session, item, party_cache, bank_holidays)
        if row["id"]:
            existing[row["id"]] = row
    save_questions(existing)
    save_party_cache(party_cache)


if __name__ == "__main__":
    main()

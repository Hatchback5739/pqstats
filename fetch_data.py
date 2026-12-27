import json
import os
from datetime import datetime, timedelta
import requests

API_URL = "https://questions-statements-api.parliament.uk/api/writtenquestions/questions"
MEMBERS_API_URL = "https://members-api.parliament.uk/api/Members"

def add_working_days(start_date_str, working_days):
    """Adds N working days (Mon-Fri) to a YYYY-MM-DD date string."""
    if not start_date_str:
        return None
    try:
        dt = datetime.strptime(start_date_str, "%Y-%m-%d").date()
    except ValueError:
        return None

    added = 0
    while added < working_days:
        dt += timedelta(days=1)
        if dt.weekday() < 5:  # 0=Mon ... 4=Fri
            added += 1
    return dt.strftime("%Y-%m-%d")

def calculate_due_date(tabled_str, house, is_named_day):
    """Cabinet Office guidelines: 2 working days (Named Day), 5 (Commons Ordinary), 10 (Lords)."""
    if not tabled_str:
        return None
    if house == "Lords":
        return add_working_days(tabled_str, 10)
    return add_working_days(tabled_str, 2 if is_named_day else 5)

def fetch_pages(params, max_pages=500):
    items = []
    take = 100
    for page in range(max_pages):
        p = {**params, "take": take, "skip": page * take, "expandMember": "true"}
        r = requests.get(API_URL, params=p, timeout=30)
        r.raise_for_status()
        results = r.json().get("results", [])
        if not results:
            break
        items.extend(results)
        if len(results) < take:
            break
    return items

def get_party(member_obj, party_cache):
    """Extracts party name, falling back to the Members API if omitted from the question object."""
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

    if member_id not in party_cache:
        try:
            r = requests.get(f"{MEMBERS_API_URL}/{member_id}", timeout=10)
            if r.status_code == 200:
                val = r.json().get("value", {})
                latest = val.get("latestParty") or {}
                party_cache[member_id] = latest.get("name") or "Unknown"
            else:
                party_cache[member_id] = "Unknown"
        except requests.RequestException:
            party_cache[member_id] = "Unknown"

    return party_cache[member_id]

def simplify(item, party_cache):
    v = item.get("value", {})
    asking = v.get("askingMember") or {}
    answering = v.get("answeringMember") or {}

    house = v.get("house") or "Commons"
    is_named = bool(v.get("isNamedDay"))
    tabled = (v.get("dateTabled") or "")[:10]
    due = calculate_due_date(tabled, house, is_named)

    return {
        "id": v.get("id"),
        "house": house,
        "dept": v.get("answeringBodyName") or "Unknown",
        "minister": answering.get("name") if answering else None,
        "mp": asking.get("name") or "Unknown",
        "party": get_party(asking, party_cache),
        "named": is_named,
        "holding": bool(v.get("answerIsHolding")),
        "tabled": tabled,
        "due": due,
        "answered": (v.get("dateAnswered") or "")[:10] or None,
    }

def main():
    os.makedirs("data", exist_ok=True)
    path = "data/questions.json"

    existing = {}
    party_cache = {}

    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for row in json.load(f).get("questions", []):
                existing[row["id"]] = row

    since = (datetime.utcnow() - timedelta(days=365)).strftime("%Y-%m-%d")

    answered = fetch_pages({"answeredWhenFrom": since, "house": "Commons"}, max_pages=500)
    unanswered = fetch_pages({"answered": "Unanswered", "house": "Commons"}, max_pages=60)

    for item in answered + unanswered:
        row = simplify(item, party_cache)
        if row["id"]:
            existing[row["id"]] = row

    output = {
        "last_updated": datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        "questions": list(existing.values()),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(output, f, separators=(",", ":"))

if __name__ == "__main__":
    main()

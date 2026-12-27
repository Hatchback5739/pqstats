import json
import os
from datetime import datetime, timedelta
import requests

API_URL = "https://questions-statements-api.parliament.uk/api/writtenquestions/questions"

def fetch_pages(params, max_pages=30):
    items = []
    take = 100
    for page in range(max_pages):
        p = {**params, "take": take, "skip": page * take}
        r = requests.get(API_URL, params=p, timeout=30)
        r.raise_for_status()
        results = r.json().get("results", [])
        if not results:
            break
        items.extend(results)
        if len(results) < take:
            break
    return items

def simplify(item):
    v = item.get("value", {})
    asking = v.get("askingMember") or {}
    answering = v.get("answeringMember") or {}

    return {
        "id": v.get("id"),
        "dept": v.get("answeringBodyName") or "Unknown",
        "minister": answering.get("name") if answering else None,
        "mp": asking.get("name") or "Unknown",
        "party": asking.get("party") or "Unknown",
        "named": bool(v.get("isNamedDay")),
        "holding": bool(v.get("answerIsHolding")),
        "tabled": (v.get("dateTabled") or "")[:10],
        "due": (v.get("dateForAnswer") or "")[:10],
        "answered": (v.get("dateAnswered") or "")[:10] or None,
    }

def main():
    os.makedirs("data", exist_ok=True)
    path = "data/questions.json"

    # Load existing records so history accumulates over time
    existing = {}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for row in json.load(f).get("questions", []):
                existing[row["id"]] = row

    since = (datetime.utcnow() - timedelta(days=30)).strftime("%Y-%m-%d")

    # 1. Recently answered or modified questions
    answered = fetch_pages({"answeredWhenFrom": since, "house": "Commons"}, max_pages=30)
    # 2. All currently unanswered questions (for the upcoming calendar)
    unanswered = fetch_pages({"answered": "Unanswered", "house": "Commons"}, max_pages=30)

    for item in answered + unanswered:
        row = simplify(item)
        if row["id"]:
            existing[row["id"]] = row

    output = {
        "last_updated": datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        "questions": list(existing.values()),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(output, f, separators=(",", ":"))  # Minified to save bandwidth

if __name__ == "__main__":
    main()

"""Turns data/*.json into the small files the website loads (data/site/*.json).

Makes no network calls. All due-date and on-time rules live here.
"""
import json
import os
from collections import Counter
from datetime import date, timedelta
import store

OUT_DIR = "data/site"
EPOCH = date(2020, 1, 1)  # Dates are shipped as day offsets from this

# Bit flags in the "f" column
ON_TIME, OPEN = 1, 2


def load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def dump(name, payload):
    with open(f"{OUT_DIR}/{name}", "w", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"), ensure_ascii=False)


def add_working_days(start, days, holidays):
    current = date.fromisoformat(start)
    while days > 0:
        current += timedelta(days=1)
        if current.weekday() < 5 and current.isoformat() not in holidays:
            days -= 1
    return current.isoformat()


def due_date(q, holidays):
    # Commons named day: the date Parliament publishes
    if q.get("named") and q.get("for_answer"):
        return q.get("for_answer")
    # Lords: the date Parliament publishes, else 10 working days
    if q["house"] == "Lords":
        return q.get("for_answer") or (add_working_days(q["tabled"], 10, holidays) if q["tabled"] else None)
    # Commons ordinary: 4 working days after the published date
    if q.get("for_answer"):
        return add_working_days(q.get("for_answer"), 4, holidays)
    return add_working_days(q["tabled"], 5, holidays) if q["tabled"] else None


def is_on_time(q, due):
    if not q["answered"] or not due:
        return False
    if q.get("named") and q.get("holding"):
        return False  # remove this line if holding answers count as on time
    return q["answered"] <= due


def offset(day):
    return (date.fromisoformat(day) - EPOCH).days if day else None


def office(member, session_start):
    """Why a member is left out of the rankings, or None."""
    if member.get("chair_seen", "") >= session_start or member.get("party") in ("Speaker", "Lord Speaker"):
        return "Speaker or deputy"
    posts = [p for p in member.get("posts") or [] if not p["end"] or p["end"] >= session_start]
    if any("Speaker" in p["name"] for p in posts):
        return "Speaker or deputy"
    return "Minister" if posts else None


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    config = load("config.json")
    session_start = config["session_start"]
    holidays = set(load("data/bank_holidays.json"))
    cached = load("data/members.json")["members"]
    questions = [q for q in store.load_questions().values() if not q.get("withdrawn")]
    questions.sort(key=lambda q: (q["answered"] or "9999", q["id"]))

    dept_names = {}
    for q in sorted(questions, key=lambda q: q["tabled"]):
        if q.get("dept_id"):
            dept_names[q["dept_id"]] = q["dept"].strip()  # latest name wins
    dept_ids = {name: i for i, name in dept_names.items()}

    # Members without an ID get a negative one: they appear by name but have no profile.
    stand_ins = {}

    def person(member_id, name, party, house):
        if not name and not member_id:
            return 0
        if member_id:
            key = str(member_id)
            if not isinstance(cached.get(key), dict) or not cached[key].get("name"):
                cached[key] = {**(cached.get(key) if isinstance(cached.get(key), dict) else {}),
                               "name": name, "party": party}
            cached[key].setdefault("house", 2 if house == "Lords" else 1)
            return member_id
        if name not in stand_ins:
            stand_ins[name] = -len(stand_ins) - 1
            cached[str(stand_ins[name])] = {"name": name, "party": party, "house": 2 if house == "Lords" else 1}
        return stand_ins[name]

    # Most visits only need this session, so older questions go in a file loaded on demand
    recent, archive, history = ({k: [] for k in "taudmpf"} for _ in range(3))
    asked, answered, latest, seen = Counter(), Counter(), {}, set()
    for q in questions:
        due = due_date(q, holidays)
        dept = q.get("dept_id") or dept_ids.get(q["dept"].strip(), 0)
        mp = person(q.get("mp_id"), q["mp"], q["party"], q["house"])
        minister = person(q.get("minister_id"), q["minister"], None, q["house"])
        flags = (ON_TIME if is_on_time(q, due) else 0) | (OPEN if not q["answered"] and not q.get("lapsed") else 0)
        last_active = max(q["tabled"], q["answered"] or "")
        if flags & OPEN or last_active >= session_start:
            cols = recent
        else:
            cols = archive if last_active >= config["last_session_start"] else history
        for key, value in zip("taudmpf", (offset(q["tabled"]), offset(q["answered"]), offset(due), dept, minister, mp, flags)):
            cols[key].append(value)
        seen.update((mp, minister))
        latest[mp] = max(latest.get(mp, ""), q["tabled"])
        if q["tabled"] >= session_start:
            asked[mp] += 1
        if (q["answered"] or "") >= session_start and minister:
            answered[minister] += 1

    members = []
    for key, m in cached.items():
        i = int(key)
        if not isinstance(m, dict) or not m.get("name") or not (m.get("current", False) or i in seen):
            continue
        members.append({
            "id": i,
            "name": m["name"],
            "sort": m.get("sort") or m["name"],
            "party": m.get("party"),
            "house": m.get("house"),
            "seat": m.get("seat"),
            "since": m.get("since"),
            "current": i > 0 and m.get("current", False),
            "status": m.get("status"),
            "office": office(m, session_start),
            "posts_known": "posts_checked" in m,
            "asked": asked[i],
            "last": latest.get(i) or m.get("last_asked"),
            # False until we know that "no last question" really means none on record
            "last_known": i in latest or "asked_checked" in m,
            "answered": answered[i],
            "minister_now": any(not p["end"] and "Speaker" not in p["name"] for p in m.get("posts") or []),
        })
    members.sort(key=lambda m: m["sort"])

    successors = {int(k): v for k, v in config["successors"].items()}
    dump("meta.json", {
        "last_updated": store.last_updated(),
        "session_start": session_start,
        "last_session_start": config["last_session_start"],
        "data_from": config["records_start"],
        "epoch": EPOCH.isoformat(),
        "holidays": sorted(holidays),
        "depts": [{
            "id": i, "name": name,
            "became": [s for s in successors.get(i, []) if s in dept_names],
            "was": [old for old, new in successors.items() if i in new and old in dept_names],
        } for i, name in sorted(dept_names.items(), key=lambda x: x[1])],
    })
    dump("members.json", members)
    dump("questions.json", recent)
    dump("archive.json", archive)
    dump("history.json", history)
    print(f"Built {len(questions)} questions, {len(members)} members, {len(dept_names)} departments")


if __name__ == "__main__":
    main()

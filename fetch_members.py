"""Refreshes data/members.json.

The member list is refreshed in full on every run. Two things need one API call per member
(posts held, and the last question asked by members we hold no questions for), so those are
done a few hundred per run, most useful first, and cached. Parliament's APIs share a rate
limit: when it is hit we save what we have and carry on next time.
"""
import json
import os
import time
from datetime import datetime, timezone
import requests

MEMBERS_API = "https://members-api.parliament.uk/api"
QUESTIONS_API = "https://questions-statements-api.parliament.uk/api/writtenquestions/questions"
MEMBERS_CACHE_PATH = "data/members.json"
QUESTIONS_PATH = "data/questions.json"
CONFIG_PATH = "config.json"

LOOKUP_BUDGET = int(os.environ.get("LOOKUP_BUDGET") or "300")
DELAY_SECONDS = 0.4


class RateLimited(Exception):
    pass


def get_json(session, url, params=None):
    for attempt in range(4):
        time.sleep(DELAY_SECONDS)
        try:
            r = session.get(url, params=params, timeout=30)
        except requests.RequestException:
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 429:
            raise RateLimited(f"Retry-After: {r.headers.get('Retry-After')}s")
        if r.status_code >= 500 and attempt < 3:
            time.sleep(2 ** attempt)
            continue
        r.raise_for_status()
        return r.json()


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def fetch_current_house(session, house_id):
    """Fetches all current members of a house (1 = Commons, 2 = Lords)."""
    members = {}
    take = 20  # The Members Search endpoint caps responses at 20 per page
    skip = 0
    while True:
        params = {"House": house_id, "IsCurrentMember": "true", "skip": skip, "take": take}
        items = get_json(session, f"{MEMBERS_API}/Members/Search", params).get("items", [])
        for item in items:
            val = item.get("value", {})
            if not val.get("id"):
                continue
            seat = val.get("latestHouseMembership") or {}
            members[str(val["id"])] = {
                "name": val.get("nameDisplayAs") or "Unknown",
                "party": (val.get("latestParty") or {}).get("name") or "Unknown",
                "sort": val.get("nameListAs"),
                "house": house_id,
                "seat": seat.get("membershipFrom"),
                "since": (seat.get("membershipStartDate") or "")[:10] or None,
                "status": (seat.get("membershipStatus") or {}).get("statusDescription"),
                "current": True,
            }
        if len(items) < take:
            return members
        skip += take


def session_posts(biography, session_start):
    """Government posts, and Speaker or Deputy Speaker posts, held at any point this session."""
    posts = []
    for kind in ("governmentPosts", "otherPosts", "committeeMemberships"):
        for post in biography.get(kind) or []:
            end = (post.get("endDate") or "")[:10]
            if end and end < session_start:
                continue
            name = post.get("name") or ""
            if kind == "governmentPosts" or "Speaker" in name:
                if "Speaker's" in name or "Speaker’s" in name:
                    continue  # e.g. membership of the Speaker's Committee
                posts.append({"name": name, "start": (post.get("startDate") or "")[:10], "end": end or None})
    return posts


def last_asked(session, member_id):
    params = {"askingMemberId": member_id, "take": 20, "sessionStatus": "Any"}
    results = get_json(session, QUESTIONS_API, params).get("results", [])
    return max(((x["value"].get("dateTabled") or "")[:10] for x in results), default=None) or None


def save(members, last_updated):
    with open(MEMBERS_CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump({"last_updated": last_updated, "members": members}, f, separators=(",", ":"))


def main():
    os.makedirs("data", exist_ok=True)
    session = requests.Session()
    session_start = load_json(CONFIG_PATH, {})["session_start"]
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    members = {k: v for k, v in load_json(MEMBERS_CACHE_PATH, {}).get("members", {}).items() if isinstance(v, dict)}

    try:
        fresh = {**fetch_current_house(session, 1), **fetch_current_house(session, 2)}
        chairs = get_json(session, f"{MEMBERS_API}/Posts/SpeakerAndDeputies/{today}")
        chairs += get_json(session, f"{MEMBERS_API}/Posts/SpeakerAndDeputies/{session_start}")
    except RateLimited as e:
        raise SystemExit(f"Rate limited before the member list was complete; nothing saved. {e}")

    for member in members.values():
        member["current"] = False
    for key, info in fresh.items():
        members.setdefault(key, {}).update(info)
    for item in chairs:
        members.setdefault(str(item["value"]["id"]), {})["chair_seen"] = today
    save(members, today)

    asked_any, asked_session, answered_session = set(), set(), set()
    for q in load_json(QUESTIONS_PATH, {}).get("questions", []):
        asker = str(q.get("mp_id"))
        asked_any.add(asker)
        if q["tabled"] >= session_start:
            asked_session.add(asker)
        if (q["answered"] or "") >= session_start:
            answered_session.add(str(q.get("minister_id")))

    # Members with no question in our data: look up their last one, once.
    jobs = [("asked", k) for k in fresh if k not in asked_any and "asked_checked" not in members[k]]
    # Posts: never checked first, then least recently checked. Within that, those who answer
    # questions, then those who ask none, as they are likeliest to hold office.
    posts = [("posts", k) for k in members if members[k].get("current") or k in answered_session]
    posts.sort(key=lambda j: (members[j[1]].get("posts_checked") or "", j[1] not in answered_session, j[1] in asked_session))
    first = [j for j in posts if "posts_checked" not in members[j[1]] and (j[1] in answered_session or j[1] not in asked_session)]
    rest = [j for j in posts if j not in set(first)]
    jobs = (first + jobs + rest)[:LOOKUP_BUDGET]

    done = 0
    try:
        for kind, key in jobs:
            if kind == "asked":
                members[key]["last_asked"] = last_asked(session, key)
                members[key]["asked_checked"] = today
            else:
                try:
                    bio = get_json(session, f"{MEMBERS_API}/Members/{key}/Biography").get("value") or {}
                except requests.HTTPError as e:
                    print(f"No biography for {key}: {e}")
                    continue
                members[key]["posts"] = session_posts(bio, session_start)
                members[key]["posts_checked"] = today
            done += 1
    except (RateLimited, requests.RequestException) as e:
        print(f"Stopped early: {e}")
    save(members, today)

    unchecked = sum("posts_checked" not in members[k] for k in fresh)
    unasked = sum(k not in asked_any and "asked_checked" not in members[k] for k in fresh)
    print(f"Saved {len(fresh)} current members; {done}/{len(jobs)} lookups done. "
          f"Still to check: posts {unchecked}, last question {unasked}")


if __name__ == "__main__":
    main()

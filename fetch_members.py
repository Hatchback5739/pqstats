import json
import os
from datetime import datetime, timezone
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

SEARCH_URL = "https://members-api.parliament.uk/api/Members/Search"
MEMBERS_CACHE_PATH = "data/members.json"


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


def fetch_current_house(session, house_id):
    """Fetches all current members of a house (1 = Commons, 2 = Lords)."""
    members = {}
    take = 20  # The Members Search endpoint caps responses at 20 per page
    skip = 0

    while True:
        params = {
            "House": house_id,
            "IsCurrentMember": "true",
            "skip": skip,
            "take": take,
        }
        r = session.get(SEARCH_URL, params=params, timeout=30)
        r.raise_for_status()
        items = r.json().get("items", [])
        if not items:
            break

        for item in items:
            val = item.get("value", {})
            member_id = val.get("id")
            if not member_id:
                continue
            latest_party = val.get("latestParty") or {}
            members[str(member_id)] = latest_party.get("name") or "Unknown"

        if len(items) < take:
            break
        skip += take

        for item in items:
            val = item.get("value", {})
            member_id = val.get("id")
            if not member_id:
                continue
            latest_party = val.get("latestParty") or {}
            members[str(member_id)] = {
                "name": val.get("nameDisplayAs") or "Unknown",
                "party": latest_party.get("name") or "Unknown",
            }

    return members


def main():
    os.makedirs("data", exist_ok=True)
    session = build_session()

    commons = fetch_current_house(session, house_id=1)
    lords = fetch_current_house(session, house_id=2)
    combined = {**commons, **lords}

    payload = {
        "last_updated": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "members": combined,
    }
    with open(MEMBERS_CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"))

    print(f"Saved {len(combined)} current members ({len(commons)} Commons, {len(lords)} Lords) to {MEMBERS_CACHE_PATH}")


if __name__ == "__main__":
    main()

import json
import os
import requests

BANK_HOLIDAYS_URL = "https://www.gov.uk/bank-holidays.json"
BANK_HOLIDAYS_PATH = "data/bank_holidays.json"


def main():
    os.makedirs("data", exist_ok=True)
    r = requests.get(BANK_HOLIDAYS_URL, timeout=20)
    r.raise_for_status()
    events = r.json().get("england-and-wales", {}).get("events", [])
    # GOV.UK only lists recent years, so keep the older dates we already hold
    known = set()
    if os.path.exists(BANK_HOLIDAYS_PATH):
        with open(BANK_HOLIDAYS_PATH, "r", encoding="utf-8") as f:
            known = set(json.load(f))
    dates = sorted(known | {event["date"] for event in events if "date" in event})

    with open(BANK_HOLIDAYS_PATH, "w", encoding="utf-8") as f:
        json.dump(dates, f, separators=(",", ":"))
    print(f"Saved {len(dates)} bank holiday dates to {BANK_HOLIDAYS_PATH}")


if __name__ == "__main__":
    main()

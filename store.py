"""Reads and writes the raw question archive, one file per year tabled.

Split by year because GitHub rejects files over 100 MB, and so that a nightly update
only rewrites the years that changed.
"""
import glob
import json
import os

QUESTIONS_DIR = "data/questions"


def load_questions():
    """Returns every stored question as {id: row}."""
    rows = {}
    for path in sorted(glob.glob(f"{QUESTIONS_DIR}/[0-9]*.json")):
        with open(path, "r", encoding="utf-8") as f:
            for row in json.load(f):
                rows[row["id"]] = row
    return rows


def year_of(row):
    return row["tabled"][:4]


def save_questions(rows, last_updated, changed_years):
    """Rewrites the files for changed_years only, as there are too many rows to redo every time."""
    os.makedirs(QUESTIONS_DIR, exist_ok=True)
    years = {year: [] for year in changed_years}
    for row in rows.values():
        if year_of(row) in years:
            years[year_of(row)].append(row)
    for year, items in years.items():
        items.sort(key=lambda r: r["id"])
        # One question per line keeps git diffs, and so the repo, small
        text = "[\n" + ",\n".join(json.dumps(i, separators=(",", ":")) for i in items) + "\n]\n"
        path = f"{QUESTIONS_DIR}/{year}.json"
        with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(path + ".tmp", path)
    with open(f"{QUESTIONS_DIR}/updated.json", "w", encoding="utf-8") as f:
        json.dump({"last_updated": last_updated}, f)


def last_updated():
    with open(f"{QUESTIONS_DIR}/updated.json", "r", encoding="utf-8") as f:
        return json.load(f)["last_updated"]

"""Download Delhi's hourly air pollution history from OpenWeather into data/.

Needs the OPENWEATHER_API_KEY environment variable. Safe to re-run: saved months are skipped.
"""
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

URL = "http://api.openweathermap.org/data/2.5/air_pollution/history?lat=28.6139&lon=77.209&start={}&end={}&appid={}"
DATA = Path(__file__).parent / "data"


def months(first, now):
    """Yield (name, start, end) per calendar month, in UTC unix seconds."""
    year, month = first
    while (year, month) <= (now.year, now.month):
        following = (year + month // 12, month % 12 + 1)
        start = datetime(year, month, 1, tzinfo=timezone.utc)
        end = datetime(*following, 1, tzinfo=timezone.utc)
        yield f"{year}-{month:02d}", int(start.timestamp()), int(min(end, now).timestamp()) - 1
        year, month = following


def fetch(url):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=90) as response:
                return json.load(response)["list"]
        except OSError as error:
            print(f"  attempt {attempt + 1} failed: {error}", flush=True)
            time.sleep(5 * (attempt + 1))


def main():
    key = os.environ["OPENWEATHER_API_KEY"]
    now = datetime.now(timezone.utc)
    DATA.mkdir(exist_ok=True)
    failures = 0
    for name, start, end in months((2020, 11), now):  # history begins 2020-11-27
        path = DATA / f"air_pollution_{name}.json"
        # the current month is still filling up, so always refetch it
        if path.exists() and name != f"{now:%Y-%m}":
            continue
        print(name, flush=True)
        rows = fetch(URL.format(start, end, key))
        if rows:
            path.write_text(json.dumps(rows))
            failures = 0
        else:
            failures += 1
            if failures == 3:
                sys.exit("3 months in a row failed; OpenWeather looks down. Re-run later.")


if __name__ == "__main__":
    spans = list(months((2025, 12), datetime(2026, 1, 2, tzinfo=timezone.utc)))
    assert [s[0] for s in spans] == ["2025-12", "2026-01"] and spans[0][2] + 1 == spans[1][1]
    main()

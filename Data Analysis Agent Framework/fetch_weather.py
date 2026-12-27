"""Download all of Delhi's Open-Meteo weather history (1940 to today), one CSV per year.

Saves data/daily/ and data/hourly/. No key needed. Safe to re-run: saved years are skipped,
except the current and previous one.
"""
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

DAILY = (
    "weather_code,temperature_2m_max,temperature_2m_min,temperature_2m_mean,"
    "apparent_temperature_max,apparent_temperature_min,apparent_temperature_mean,sunrise,sunset,"
    "daylight_duration,sunshine_duration,precipitation_sum,rain_sum,snowfall_sum,"
    "precipitation_hours,wind_speed_10m_max,wind_gusts_10m_max,wind_direction_10m_dominant,"
    "shortwave_radiation_sum,et0_fao_evapotranspiration"
)
HOURLY = (
    "temperature_2m,relative_humidity_2m,dew_point_2m,apparent_temperature,wet_bulb_temperature_2m,"
    "precipitation,rain,snowfall,snow_depth,weather_code,pressure_msl,surface_pressure,"
    "cloud_cover,cloud_cover_low,cloud_cover_mid,cloud_cover_high,et0_fao_evapotranspiration,"
    "vapour_pressure_deficit,wind_speed_10m,wind_speed_100m,wind_direction_10m,"
    "wind_direction_100m,wind_gusts_10m,soil_temperature_0_to_7cm,soil_temperature_7_to_28cm,"
    "soil_temperature_28_to_100cm,soil_temperature_100_to_255cm,soil_moisture_0_to_7cm,"
    "soil_moisture_7_to_28cm,soil_moisture_28_to_100cm,soil_moisture_100_to_255cm,"
    "boundary_layer_height,total_column_integrated_water_vapour,is_day,sunshine_duration,"
    "shortwave_radiation,direct_radiation,diffuse_radiation,direct_normal_irradiance,"
    "terrestrial_radiation"
)
URL = (
    "https://archive-api.open-meteo.com/v1/archive?latitude=28.6139&longitude=77.209"
    "&timezone=Asia%2FKolkata&format=csv&{}={}&start_date={}&end_date={}"
)
DATA = Path(__file__).parent / "data"


def parse(text):
    """Drop the location preamble, leaving the CSV header and rows."""
    table = text.replace("\r\n", "\n").split("\n\n", 1)[1].strip()
    assert table.startswith("time,"), table[:100]
    return table + "\n"


def wait_for(reason):
    """Seconds to wait out a rate limit, or None if only tomorrow will do."""
    if "Daily" in reason:
        return None
    return 600 if "Hourly" in reason else 65


def fetch(url):
    failures = 0
    while failures < 5:
        try:
            with urllib.request.urlopen(url, timeout=120) as response:
                return parse(response.read().decode())
        except urllib.error.HTTPError as error:
            if error.code == 429:
                reason = json.load(error).get("reason", "")
                print(f"  rate limited: {reason}", flush=True)
                if wait_for(reason) is None:
                    sys.exit("Daily limit reached. Re-run tomorrow to resume.")
                time.sleep(wait_for(reason))
                continue
            if error.code < 500:
                sys.exit(f"HTTP {error.code}: {error.read().decode()}")
            print(f"  {error}", flush=True)
        except OSError as error:
            print(f"  {error}", flush=True)
        failures += 1
        time.sleep(30)
    sys.exit("Giving up. Re-run later to resume.")


def main():
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    # daily first: it is far cheaper, so it completes even if the hourly run hits the daily limit
    for kind, variables, pause in (("daily", DAILY, 6), ("hourly", HOURLY, 13)):
        folder = DATA / kind
        folder.mkdir(parents=True, exist_ok=True)
        for year in range(1940, today.year + 1):
            path = folder / f"delhi_{kind}_{year}.csv"
            if path.exists() and year < today.year - 1:
                continue
            url = URL.format(kind, variables, date(year, 1, 1), min(date(year, 12, 31), today))
            table = fetch(url)
            # write then rename, so an interrupted run never leaves a half file that gets skipped
            part = path.with_suffix(".part")
            part.write_text(table, encoding="utf-8")
            part.replace(path)
            print(kind, year, flush=True)
            time.sleep(pause)  # free tier: 600 weighted calls a minute


if __name__ == "__main__":
    assert parse("lat,lon\n1,2\n\ntime,t\nx,1\n") == "time,t\nx,1\n"
    assert wait_for("Daily API request limit exceeded") is None
    assert wait_for("Minutely API request limit exceeded") == 65
    main()

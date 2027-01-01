"""Weather fetching and analysis for any location. The hard rules are in rules.py."""
import json
import logging
import re
import shutil
import threading
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

import rules

CACHE = rules.DATA / "cache"
PLACES_KEPT = 200  # saved past weather is about 1 MB a place
log = logging.getLogger("uvicorn.error")
COLUMNS = ["tmax", "tmin", "rain", "wind", "rh"]
OPENWEATHER = "https://api.openweathermap.org"
# usual growth stage by month in the north Indian hills
CALENDAR = {
    "BLUEBERRY": "DORMANCY BUD_BREAK FLOWERING FRUIT_SET HARVESTING VEGETATIVE VEGETATIVE VEGETATIVE VEGETATIVE VEGETATIVE VEGETATIVE DORMANCY",
    "RASPBERRY": "DORMANCY DORMANCY BUD_BREAK VEGETATIVE FLOWERING HARVESTING VEGETATIVE VEGETATIVE RIPENING HARVESTING HARVESTING DORMANCY",
    "STRAWBERRY": "FLOWERING FLOWERING HARVESTING HARVESTING HARVESTING NURSERY NURSERY NURSERY VEGETATIVE VEGETATIVE VEGETATIVE FLOWERING",
    "APPLE": "DORMANCY DORMANCY BUD_BREAK FLOWERING FRUIT_SET FRUIT_SET RIPENING RIPENING HARVESTING VEGETATIVE VEGETATIVE DORMANCY",
}


_fetching = {}  # a lock per place: two analyses of one place must not fetch or write it at once


def estimate_stage(crop, month):
    return CALENDAR[crop].split()[month - 1]


def in_north_hills(lat, lon, elevation):
    """Where the month calendar holds. shortcut: a box and a height, not a climate map."""
    return 29 <= lat <= 35.5 and 73.5 <= lon <= 81 and elevation >= 600


def parse_coordinates(text):
    match = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*[, ]\s*(-?\d+(?:\.\d+)?)\s*", text)
    if not match:
        return None
    lat, lon = float(match[1]), float(match[2])
    return (lat, lon) if -90 <= lat <= 90 and -180 <= lon <= 180 else None


def _get(url, timeout=30):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.read().decode()


def find_places(query, key):
    coordinates = parse_coordinates(query)
    if coordinates:
        lat, lon = coordinates
        return [{"name": f"{lat:.4f}, {lon:.4f}", "detail": "Coordinates", "lat": lat, "lon": lon}]
    name, _, region = query.strip().partition(",")
    url = f"{OPENWEATHER}/geo/1.0/direct?" + urllib.parse.urlencode({"q": name.strip(), "limit": 5, "appid": key})
    places = [{"name": hit["name"], "detail": ", ".join(x for x in (hit.get("state"), hit.get("country")) if x),
               "lat": hit["lat"], "lon": hit["lon"]} for hit in json.loads(_get(url))]
    wanted = [word.strip().lower() for word in region.split(",") if word.strip()]
    matched = [p for p in places if all(word in p["detail"].lower() for word in wanted)]
    return matched or places


def _code(condition):
    """OpenWeather condition id as the WMO code the page draws icons from."""
    if condition >= 800:
        return {800: 0, 801: 1, 802: 2}.get(condition, 3)
    if 520 <= condition < 600:
        return 80
    return {2: 95, 3: 51, 5: 61, 6: 71, 7: 45}[condition // 100]


def _reading(item):
    main = item["main"]
    return {"temperature_2m": main["temp"], "apparent_temperature": main["feels_like"],
            "relative_humidity_2m": main["humidity"], "wind_speed_10m": round(item["wind"]["speed"] * 3.6, 1),
            "weather_code": _code(item["weather"][0]["id"])}


def forecast(lat, lon, key, get=None):
    """(hourly table for the next 5 days, UTC offset, height in metres, conditions now).

    The free plan gives a reading every 3 hours: hours in between are filled in.
    """
    get = get or _get
    query = urllib.parse.urlencode({"lat": lat, "lon": lon, "units": "metric", "appid": key})
    current = json.loads(get(f"{OPENWEATHER}/data/2.5/weather?{query}"))
    ahead = json.loads(get(f"{OPENWEATHER}/data/2.5/forecast?{query}"))
    offset = timedelta(seconds=ahead["city"]["timezone"])

    def local(stamp):
        return datetime.fromtimestamp(stamp, timezone.utc).replace(tzinfo=None, minute=0, second=0) + offset

    def hour(stamp):  # a half-hour time zone must still land on whole hours
        return local(stamp).replace(minute=0)

    steps = pd.DataFrame([_reading(x) | {"precipitation": x.get("rain", {}).get("3h", 0) / 3
                                         + x.get("snow", {}).get("3h", 0) / 3} for x in ahead["list"]],
                         index=pd.DatetimeIndex([hour(x["dt"]) for x in ahead["list"]]))
    # each step's rain fell in the three hours before it
    every = pd.date_range(steps.index[0] - timedelta(hours=2), steps.index[-1], freq="h")
    hourly = steps.reindex(every).bfill()
    hourly["temperature_2m"] = steps["temperature_2m"].reindex(every).interpolate().bfill()
    read = _reading(current)  # named as the page expects, like the hourly strip
    now = {"hour": local(current["dt"]).hour, "temp": read["temperature_2m"], "feels": read["apparent_temperature"],
           "rh": read["relative_humidity_2m"], "wind": read["wind_speed_10m"], "code": read["weather_code"]}
    sea, ground = current["main"].get("sea_level"), current["main"].get("grnd_level")
    # the height of the weather model's ground, worked out from the air pressure there
    height = 44330 * (1 - (ground / sea) ** 0.1903) if sea and ground else 0
    return hourly, offset, height, now


def to_daily(hourly, least=20):
    days = hourly.resample("D").agg({"temperature_2m": ["max", "min", "count"], "precipitation": "sum",
                                     "wind_speed_10m": "max", "relative_humidity_2m": "mean"})
    days.columns = ["tmax", "tmin", "hours", "rain", "wind", "rh"]
    return days[days["hours"] >= least][COLUMNS]


def _nasa(lat, lon, today):
    names = {"T2M_MAX": "tmax", "T2M_MIN": "tmin", "PRECTOTCORR": "rain", "WS10M_MAX": "wind", "RH2M": "rh"}
    url = "https://power.larc.nasa.gov/api/temporal/daily/point?" + urllib.parse.urlencode(
        {"parameters": ",".join(names), "community": "AG", "latitude": lat, "longitude": lon,
         "start": "19810101", "end": f"{today:%Y%m%d}", "format": "JSON"})
    data = json.loads(_get(url, timeout=120))
    table = pd.DataFrame(data["properties"]["parameter"]).rename(columns=names)[COLUMNS]
    table.index = pd.to_datetime(table.index, format="%Y%m%d")
    table = table.replace(-999, np.nan).dropna(subset=["tmax", "tmin"])
    table["wind"] *= 3.6
    table["grid_m"] = data["geometry"]["coordinates"][2]
    return table


def _forget_old(newest):
    others = sorted((p for p in CACHE.iterdir() if p.is_dir() and p != newest), key=lambda p: p.stat().st_mtime)
    for path in others[:max(0, len(others) - (PLACES_KEPT - 1))]:
        shutil.rmtree(path, ignore_errors=True)


def history(lat, lon, today, elevation):
    """(daily past weather since 1981 or None, note). OpenWeather sells history separately, so this is NASA POWER."""
    note = (f"Past weather is from NASA POWER, a coarse grid, adjusted to a height of {elevation:.0f} m. "
            "Treat it as rough: hill nights can read a few degrees warm, so frost is undercounted.")
    path = CACHE / f"{lat:.3f}_{lon:.3f}" / "nasa_raw.csv"
    with _fetching.setdefault(path, threading.Lock()):
        table = pd.read_csv(path, index_col=0, parse_dates=True) if path.exists() else None
        if table is None or time.time() - path.stat().st_mtime >= 12 * 3600:
            try:
                table = _nasa(lat, lon, today)
                path.parent.mkdir(parents=True, exist_ok=True)
                table.to_csv(path.with_suffix(".tmp"))
                path.with_suffix(".tmp").replace(path)
                _forget_old(path.parent)
            except Exception as error:
                log.warning("past weather not fetched: %s", type(error).__name__)
                if table is None:
                    return None, "NASA's weather service did not answer, so there is no past weather. Run again later."
                note += " NASA did not answer, so this is an older saved copy."
    # the grid cell's height is an average; correct the temperatures to the farm's (6.5 degrees per km)
    table = table.copy()
    table[["tmax", "tmin"]] = table[["tmax", "tmin"]].add((table["grid_m"] - elevation) * 0.0065, axis=0)
    return table[COLUMNS], note


def chill_hours(daily):
    """Estimated hours at or below 7.2 °C from each day's minimum and maximum (sine curve)."""
    middle = (daily["tmax"] + daily["tmin"]) / 2
    swing = ((daily["tmax"] - daily["tmin"]) / 2).clip(lower=0.01)
    return 24 / np.pi * np.arccos(((middle - 7.2) / swing).clip(-1, 1))


def _past_windows(daily, start, length):
    """The same calendar window in each of up to 30 earlier years."""
    for back in range(1, 31):
        first = pd.Timestamp(start) - pd.DateOffset(years=back)
        part = daily.loc[first:first + pd.Timedelta(days=length - 1)]
        if len(part) >= length * 0.9:
            yield part


def normals(daily, day):
    parts = list(_past_windows(daily, day - timedelta(days=7), 15))
    if len(parts) < 5:
        return None
    sample = pd.concat(parts)
    return {"tmax": sample["tmax"].mean(), "tmin": sample["tmin"].mean(), "rain": sample["rain"].mean(),
            "tmax_high": sample["tmax"].quantile(0.9), "tmin_low": sample["tmin"].quantile(0.1), "years": len(parts)}


def month_ahead(daily, start, frost_c, heat_c):
    """What the 30 days from `start` have usually brought."""
    parts = list(_past_windows(daily, start, 30))
    if len(parts) < 5:
        return None
    rain = pd.Series([p["rain"].sum() for p in parts])
    frost = pd.Series([(p["tmin"] <= frost_c).sum() for p in parts])
    heat = pd.Series([(p["tmax"] >= heat_c).sum() for p in parts])
    return {
        "years": len(parts), "start": str(start), "end": str(start + timedelta(days=29)),
        "tmax": float(np.mean([p["tmax"].mean() for p in parts])), "tmin": float(np.mean([p["tmin"].mean() for p in parts])),
        "rain": rain.mean(), "rain_low": rain.quantile(0.1), "rain_high": rain.quantile(0.9),
        "frost_nights": frost.mean(), "frost_chance": (frost > 0).mean(), "heat_days": heat.mean(),
        "heavy_rain_chance": float(np.mean([(p["rain"] >= 50).any() for p in parts])),
    }


def trends(daily, frost_c, heat_c, south=False):
    table = pd.DataFrame({"mean": (daily["tmax"] + daily["tmin"]) / 2, "rain": daily["rain"],
                          "frost": daily["tmin"] <= frost_c, "heat": daily["tmax"] >= heat_c,
                          "chill": chill_hours(daily).where(daily.index.month.isin([5, 6, 7, 8] if south else [11, 12, 1, 2]), 0)})
    years = table.groupby(table.index.year).agg(
        {"mean": "mean", "rain": "sum", "frost": "sum", "heat": "sum", "chill": "sum"})
    years = years[table.groupby(table.index.year).size() >= 360]
    result = []
    for decade, group in years.groupby(years.index // 10 * 10):
        # chill is summed by calendar year: four winter months, which differ by hemisphere
        result.append({"decade": int(decade), "years": len(group), **group.mean().to_dict()})
    return result


def spray_days(hourly, now):
    """Dates with three calm, dry daylight hours in a row."""
    rain = hourly["precipitation"].shift(-1)  # rain is stamped at the end of its hour
    calm = (hourly["wind_speed_10m"] <= 20) & (rain == 0) & (hourly.index >= now)
    calm &= (hourly.index.hour >= 6) & (hourly.index.hour < 18)
    run = calm.astype(int).rolling(3).sum() == 3
    return {d for d in hourly.index[run].date}


def remaining(days, hourly, now):
    """The daily forecast with today cut down to the hours still to come."""
    rest = hourly[(hourly.index >= now) & (hourly.index.date == now.date())].dropna(subset=["temperature_2m"])
    result = days[days.index.date > now.date()]
    if rest.empty:
        return result
    today = pd.DataFrame({"tmax": rest["temperature_2m"].max(), "tmin": rest["temperature_2m"].min(),
                          "rain": rest["precipitation"].sum(), "wind": rest["wind_speed_10m"].max(),
                          "rh": rest["relative_humidity_2m"].mean()}, index=[pd.Timestamp(now.date())])
    return pd.concat([today, result])


def plan(days, sprays, stages, limits, protected=False):
    """Rule-based decisions for the forecast period. `stages` holds the growth stage for each day."""
    items = []

    def add(severity, title, dates, detail):
        items.append({"severity": severity, "title": title, "dates": [str(d.date()) for d in dates], "detail": detail})

    stage = pd.Series(stages, index=days.index)
    heat_stages = limits["heat_stages"] or list(rules.STAGES)
    inside = " These are outdoor figures: check inside temperature." if protected else ""

    frost = days.index[(days["tmin"] <= limits["frost_c"]) & stage.isin(rules.frost_stages(limits))]
    if len(frost):
        add("critical", "Protect against frost", frost,
            f"Night minimum at or below {limits['frost_c']} °C. Have covers and heating or irrigation ready." + inside)
    heat = days.index[(days["tmax"] >= limits["heat_c"]) & stage.isin(heat_stages)]
    if len(heat):
        add("serious", "Shade and cool", heat,
            f"Day maximum at or above {limits['heat_c']} °C. Water early and set shade." + inside)
    heavy = days.index[days["rain"] >= 20]
    if len(heavy):
        add("serious", "Prepare drainage for heavy rain", heavy,
            "20 mm or more in a day. Clear gutters and drains beforehand, and do not spray."
            if protected else "20 mm or more in a day. Clear drains beforehand, hold irrigation and do not spray.")
    week = days.iloc[:7]
    if not protected and week["rain"].sum() < 5:
        add("warning", "Plan irrigation for a dry week", week.index[:1],
            f"Only {week['rain'].sum():.0f} mm forecast in the next {len(week)} days. Check root-zone moisture.")
    humid = days.index[days["rh"] >= limits["humid_pct"]]
    if len(humid) >= 3:
        add("warning", "Scout for fungal disease", humid,
            f"{len(humid)} days average {limits['humid_pct']}% humidity or more outdoors.")
    flowering = stage.isin(["FLOWERING", "FLOWERING_BUDDING"])
    if flowering.any():
        add("warning", "No spraying while flowering", days.index[flowering][:7], "Protect pollinators.")
    open_days = days.index[:7][~flowering.iloc[:7]]
    if len(open_days):
        windows = [d for d in open_days if d.date() in sprays and days.loc[d, "rain"] < 20]
        detail = "Calm, dry daylight hours. Spray only if there is a reason to." if windows else "Wind or rain on every day."
        if windows and stage[windows].isin(["RIPENING", "HARVESTING"]).any():
            detail += " Check the pre-harvest interval and record the lockout."
        add("good" if windows else "warning", "Spray windows this week" if windows else "No spray window this week",
            windows, detail)
    return items

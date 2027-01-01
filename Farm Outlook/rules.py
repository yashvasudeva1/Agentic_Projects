"""The hard rules: which warnings apply and which activities are allowed today."""
import json
import os
import threading
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).parent
DATA = Path(os.environ.get("DATA_DIR") or ROOT)  # what the app writes, so a server can keep it on a disk
CUSTOM = DATA / "custom_crops.json"  # crops added in the app
ACTIVITIES = ["irrigate", "fertigate", "substrate flush", "frost protection", "shade or cooling", "ventilate",
              "spray", "scout", "prune", "harvest", "drainage check"]
STAGES = {"PRUNING", "VEGETATIVE", "FLOWERING_BUDDING", "NURSERY", "BUD_BREAK", "FLOWERING", "FRUIT_SET",
          "RIPENING", "HARVESTING", "DORMANCY"}
FROST_STAGES = {"BUD_BREAK", "FLOWERING_BUDDING", "FLOWERING", "FRUIT_SET", "RIPENING", "HARVESTING"}


CUSTOM_CROPS = 100
_writing = threading.Lock()


@dataclass
class Block:
    crop: str
    stage: str
    protected: bool = False
    open_issue: bool = False
    last_irrigation: date | None = None
    last_spray: date | None = None
    lockout_end: date | None = None
    rain_24h: float | None = None  # mm already fallen, as the farmer reports it: the forecast only looks ahead


@dataclass
class Assessment:
    facts: list
    warnings: list
    allowed: list


def _read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def load_crops():
    return _read(ROOT / "crops.json") | _read(CUSTOM)


def frost_stages(limits):
    """Trees and canes in the built-in list are only hurt around flower and fruit; young vegetables die of frost."""
    return FROST_STAGES if limits.get("hardy_when_leafy") else STAGES - {"DORMANCY"}


def built_in(name):
    return name in _read(ROOT / "crops.json")


def add_crop(name, heat_c, frost_c, humid_pct):
    """Adds a crop, or changes one added earlier."""
    crop = {"heat_c": heat_c, "frost_c": frost_c, "humid_pct": humid_pct, "heat_stages": None, "source": "added in the app"}
    with _writing:
        crops = _read(CUSTOM) | {name: crop}
        if len(crops) > CUSTOM_CROPS:
            raise ValueError("no room for more crops")
        CUSTOM.parent.mkdir(parents=True, exist_ok=True)
        partly = CUSTOM.with_suffix(".tmp")  # a crash while writing must not lose the list
        partly.write_text(json.dumps(crops, indent=1), encoding="utf-8")
        partly.replace(CUSTOM)


def assess(block, weather, crops, now):
    limits = crops[block.crop]
    today = now.date()
    ahead = weather.loc[(weather.index >= now) & (weather.index < now + timedelta(hours=48))]
    if ahead["temperature_2m"].count() < 40:
        raise ValueError("forecast does not cover the next 48 hours")

    low, high = ahead["temperature_2m"].min(), ahead["temperature_2m"].max()
    rain = ahead["precipitation"].sum()
    facts = [f"Next 48 hours outdoors: {low:.0f} to {high:.0f} °C, {rain:.1f} mm rain",
             f"{(ahead['relative_humidity_2m'] >= limits['humid_pct']).sum()} of the next 48 hours have "
             f"humidity of {limits['humid_pct']}% or more"]
    if block.last_irrigation:
        facts.append(f"Last irrigation {(today - block.last_irrigation).days} days ago")
    if block.last_spray:
        facts.append(f"Last spray {(today - block.last_spray).days} days ago")
    if block.open_issue:
        facts.append("There is an open scouting issue")

    frost = block.stage in frost_stages(limits) and low <= limits["frost_c"]
    heat = high >= limits["heat_c"] and (limits["heat_stages"] is None or block.stage in limits["heat_stages"])
    warnings = []
    for raised, kind, what in ((frost, "Frost", f"minimum {low:.0f} °C"), (heat, "Heat", f"maximum {high:.0f} °C")):
        if not raised:
            continue
        if block.protected:
            warnings.append(f"Outside forecast {what} in the next 48 h: check inside temperature")
        else:
            warnings.append(f"{kind} risk: {what} forecast in the next 48 h")
    facts += warnings

    fallen = block.rain_24h or 0
    if block.rain_24h is not None:
        facts.append(f"Rain already fallen in the last 24 hours: {fallen:.0f} mm")
    if fallen >= 20:
        warnings.append(f"Heavy rain in the last 24 hours ({fallen:.0f} mm): check drainage and do not spray today")
        facts.append(warnings[-1])

    # rain is stamped at the end of its hour; missing values compare as not calm
    rain_in_hour = weather["precipitation"].shift(-1).reindex(ahead.index)
    calm = (ahead["wind_speed_10m"] <= 20) & (rain_in_hour == 0)
    calm = calm[(ahead.index.date == today) & (ahead.index.hour >= 6) & (ahead.index.hour < 18)]
    wet_day = weather.loc[weather.index.date == today, "precipitation"].sum() + fallen >= 20
    spray_window = bool((calm.astype(int).rolling(3).sum() == 3).any()) and not wet_day
    if not spray_window:
        facts.append("No spray window today (wind over 20 km/h, rain, 20 mm or more today, or too little daylight left)")

    unrecorded = block.last_spray is not None and (block.lockout_end is None or block.lockout_end < block.last_spray)
    if unrecorded and block.stage in ("RIPENING", "HARVESTING"):
        warnings.append("Spray lockout end not recorded for the last spray: check before picking")
        facts.append(warnings[-1])

    locked = block.lockout_end is not None and block.lockout_end >= today
    if locked:
        warnings.append(f"Spray lockout: do not pick until after {block.lockout_end.day} {block.lockout_end:%b %Y}")
        facts.append(warnings[-1])

    blocked = set()
    if not spray_window or block.stage in ("FLOWERING", "FLOWERING_BUDDING"):  # bees
        blocked.add("spray")
    if block.stage not in ("DORMANCY", "PRUNING"):
        blocked.add("prune")
    if block.stage not in ("RIPENING", "HARVESTING") or unrecorded or locked:
        blocked.add("harvest")
    if not frost:
        blocked.add("frost protection")
    if not heat:
        blocked.add("shade or cooling")
    if not block.protected:
        blocked.add("ventilate")
    return Assessment(facts, warnings, [a for a in ACTIVITIES if a not in blocked])

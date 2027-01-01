"""Web app:  python -m uvicorn server:app --port 8100   (a public server needs APP_PASSWORD: see README)"""
import base64
import logging
import math
import re
import secrets
import threading
import time
import traceback
import urllib.error
import uuid
from datetime import date, datetime, timedelta, timezone

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

import gemini
import outlook
import rules

# no API docs pages: they load scripts from another site
app = FastAPI(title="Weather and crop decisions", docs_url=None, redoc_url=None, openapi_url=None)
log = logging.getLogger("uvicorn.error")
LOCAL = ["localhost", "127.0.0.1", "testserver"]
# requests a minute from one address; wrong passwords count too
LIMITS = {"/api/analyses": 10, "/api/places": 30, "/api/crops": 5, "password": 10}
RUNNING = 8  # analyses at once
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                               "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def setting(name):
    return gemini.api_key(rules.ROOT / ".env", name)


def settings(hosts, password, required):
    """The host names to answer to. Refuses to start a public server that anyone could use."""
    extra = [h.strip() for h in (hosts or "").split(",") if h.strip()]
    if (extra or required) and not password:
        raise RuntimeError("Set APP_PASSWORD: a public server would let anyone spend your API keys.")
    if password and len(password) < 12:
        raise RuntimeError("APP_PASSWORD must be at least 12 characters.")
    return LOCAL + extra


PASSWORD = setting("APP_PASSWORD")
# blocks other websites reaching this server through a rebound DNS name
app.add_middleware(TrustedHostMiddleware,
                   allowed_hosts=settings(setting("ALLOWED_HOSTS"), PASSWORD, setting("REQUIRE_PASSWORD")))
jobs = {}
# shortcut: limits and jobs live in memory, so run one worker; use a shared store to run more
hits = {}


def recent(kind, address):
    if len(hits) > 10000:
        hits.clear()
    times = hits.setdefault((kind, address), [])
    times[:] = [t for t in times if t > time.monotonic() - 60]
    return times


def signed_in(header):
    try:
        given = base64.b64decode(header.removeprefix("Basic "), validate=True).partition(b":")[2]
    except ValueError:
        return False
    return secrets.compare_digest(given, PASSWORD.encode())


def turned_away(request):
    path, address = request.url.path, request.client.host if request.client else ""
    too_many = JSONResponse({"detail": "Too many requests. Wait a minute and try again."}, 429, {"Retry-After": "60"})
    if PASSWORD and path != "/health":
        wrong = recent("password", address)
        if len(wrong) >= LIMITS["password"]:
            return too_many
        header = request.headers.get("authorization", "")
        if not signed_in(header):
            if header:
                wrong.append(time.monotonic())
            return JSONResponse({"detail": "Sign in to use this app."}, 401, {"WWW-Authenticate": 'Basic realm="Farm"'})
    if int(request.headers.get("content-length") or 0) > 10000:
        return JSONResponse({"detail": "Request too large."}, 413)
    if path in LIMITS and (request.method == "POST" or path == "/api/places"):
        times = recent(path, address)
        if len(times) >= LIMITS[path]:
            return too_many
        times.append(time.monotonic())
    return None


@app.middleware("http")
async def guard(request, call_next):
    response = turned_away(request) or await call_next(request)
    response.headers.update(HEADERS)
    return response


def redact(text):
    return re.sub(r"\b(appid|key)=[^&\s'\"]+", r"\1=***", text)


@app.exception_handler(RequestValidationError)
def refused(request, error):
    # the messages only: echoing the input back crashes on NaN
    return JSONResponse({"detail": [{"msg": e["msg"]} for e in error.errors()]}, status_code=422)


class Request(BaseModel):
    name: str = Field(max_length=120)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    crop: str = Field(max_length=40)
    stage: str | None = None
    protected: bool = False
    open_issue: bool = False
    last_irrigation: date | None = None
    last_spray: date | None = None
    lockout_end: date | None = None
    rain_24h: float | None = Field(None, ge=0, le=1000)
    height_m: float | None = Field(None, ge=-400, le=6000)  # the farm's, if the person knows it

    @model_validator(mode="after")
    def check(self):
        if self.crop not in rules.load_crops():
            raise ValueError("unknown crop")
        if self.stage and self.stage not in rules.STAGES:
            raise ValueError("unknown growth stage")
        latest = date.today() + timedelta(days=1)
        if any(d and d > latest for d in (self.last_irrigation, self.last_spray)):
            raise ValueError("last irrigation and last spray cannot be in the future")
        return self


def why(error):
    # only the status and error type: nothing from the request, which carries the key
    code = getattr(error, "code", None)
    return f"HTTP {code}" if code else type(error).__name__


class Crop(BaseModel):
    # letters and spaces only: the name is shown on the page and sent to Gemini
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z ]{1,39}$")
    heat_c: float = Field(ge=10, le=55)
    frost_c: float = Field(ge=-30, le=15)
    humid_pct: int = Field(ge=50, le=100)

    @model_validator(mode="after")
    def check(self):
        if self.frost_c >= self.heat_c:
            raise ValueError("the frost limit must be below the heat limit")
        return self


def sky(hourly, now):
    """Conditions this hour, the next 24 hours, and each day's worst daytime weather code."""
    coming = hourly[hourly.index >= now.replace(minute=0, second=0, microsecond=0)].head(24)
    hours = [{"hour": t.hour, "temp": row.get("temperature_2m"), "feels": row.get("apparent_temperature"),
              "rh": row.get("relative_humidity_2m"), "wind": row.get("wind_speed_10m"),
              "rain": row.get("precipitation"), "code": row.get("weather_code")} for t, row in coming.iterrows()]
    codes = {}
    if "weather_code" in hourly:
        daytime = hourly[(hourly.index.hour >= 6) & (hourly.index.hour < 19)]["weather_code"].dropna()
        codes = {str(day): int(code) for day, code in daytime.groupby(daytime.index.date).max().items()}
    return hours, codes


def with_current(ahead, hours, current, today):
    """The reading for right now replaces this hour's forecast, and counts towards today's range."""
    if hours:
        hours[0] |= current
    day = ahead.index.date == today
    ahead.loc[day, "tmax"] = ahead.loc[day, "tmax"].clip(lower=current["temp"])
    ahead.loc[day, "tmin"] = ahead.loc[day, "tmin"].clip(upper=current["temp"])


def clean(value):
    """JSON has no NaN and no NumPy numbers."""
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v) for v in value]
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float):
        return None if math.isnan(value) else round(value, 2)
    return value


class StageNeeded(Exception):
    """The analysis cannot go on; the message says what the person must do."""


def today_decisions(block, hourly, extra_facts, now, rank=True):
    assessment = rules.assess(block, hourly, rules.load_crops(), now)
    assessment.facts += extra_facts
    result = {"warnings": assessment.warnings, "facts": assessment.facts, "activities": [], "note": None}
    if not rank:
        return result | {"pending": True}
    key = gemini.api_key(rules.ROOT / ".env")
    if key is None:
        result["note"] = "Today's jobs are not ranked: no Gemini key is set up. Warnings and decisions still apply."
    else:
        try:
            for activity, score, confidence in gemini.shown(gemini.rank(block, assessment, key)):
                result["activities"].append({"name": activity, "urgency": gemini.LABELS[min(3, int(score + 0.5))],
                                             "score": score, "confidence": confidence})
        except Exception as error:
            log.warning("Gemini ranking failed: %s", why(error))
            result["note"] = f"Gemini could not rank today's jobs ({why(error)}). Warnings and decisions still apply."
    return result


def openweather_key():
    key = gemini.api_key(rules.ROOT / ".env", "OPENWEATHER_API_KEY")
    if key is None:
        raise StageNeeded("Add OPENWEATHER_API_KEY to the .env file to fetch weather.")
    return key


def openweather_problem(error):
    # never the request: its address carries the key
    if error.code == 401:
        return "OpenWeather refused the key. A new key can take a couple of hours to start working."
    if error.code == 429:
        return "OpenWeather's free limit is reached for now. Try again in a few minutes."
    return f"The weather could not be fetched ({why(error)})."


def analyse(job, request):
    say = lambda message: job.update(progress=message)
    say("Fetching the forecast from OpenWeather")
    # "now" must be in the location's own time, like the forecast
    hourly, offset, elevation, current = outlook.forecast(request.lat, request.lon, openweather_key())
    if request.height_m is not None:
        elevation = request.height_m
    if not request.stage and request.crop not in outlook.CALENDAR:
        raise StageNeeded("Pick the growth stage. There is no month calendar for this crop.")
    if not request.stage and not outlook.in_north_hills(request.lat, request.lon, elevation):
        raise StageNeeded("Pick the growth stage. Guessing it from the month only works in the north Indian hills.")

    def stage_for(day):
        return request.stage or outlook.estimate_stage(request.crop, day.month)

    now = datetime.now(timezone.utc).replace(tzinfo=None) + offset
    today = now.date()
    days = outlook.to_daily(hourly, least=1)
    # today is what is left of it; a far day with only a few hours would mislead
    counts = hourly.groupby(hourly.index.date).size()
    ahead = days[[d.date() == today or (d.date() > today and counts[d.date()] >= 12) for d in days.index]]

    stage = stage_for(today)
    coming = outlook.remaining(ahead, hourly, now)
    # an estimated stage moves on with the calendar during the forecast period
    stages = [stage_for(d) for d in coming.index]
    limits = rules.load_crops()[request.crop]
    block = rules.Block(
        crop=request.crop, stage=stage, protected=request.protected, open_issue=request.open_issue,
        last_irrigation=request.last_irrigation, last_spray=request.last_spray, lockout_end=request.lockout_end,
        rain_24h=request.rain_24h)

    fallen = request.rain_24h or 0
    sprays = outlook.spray_days(hourly, now)
    if fallen + coming["rain"][coming.index.date == today].sum() >= 20:
        sprays -= {today}
    plan = outlook.plan(coming, sprays, stages, limits, request.protected)
    if fallen >= 20:
        plan = [item for item in plan if item["title"] != "Plan irrigation for a dry week"]
        urgent = sum(item["severity"] == "critical" for item in plan)
        plan.insert(urgent, {"severity": "serious", "title": "Check drainage after heavy rain", "dates": [str(today)],
                             "detail": f"{fallen:.0f} mm fell in the last 24 hours. Open drains, look for standing water and hold irrigation."})
    if request.open_issue:
        urgent = sum(item["severity"] == "critical" for item in plan)
        plan.insert(urgent, {"severity": "serious", "title": "Check the open pest or disease issue",
                             "dates": [str(today)], "detail": "Scout the affected plants and decide on treatment."})
    hours, codes = sky(hourly, now)
    if current:
        with_current(ahead, hours, current, today)
    result = {
        "now": current, "hours": hours,
        "location": {"name": request.name, "lat": request.lat, "lon": request.lon},
        "crop": request.crop, "stage": stage, "stage_estimated": not request.stage, "made": f"{now:%Y-%m-%d %H:%M}",
        "plan": plan, "limits": limits, "rain_24h": request.rain_24h, "history": None, "month": None,
        "today": today_decisions(block, hourly, [], now, rank=False),  # warnings need no history
        "days": [{"date": str(d.date()), "code": codes.get(str(d.date())), **row} for d, row in ahead.iterrows()],
    }
    job["result"] = clean(result)  # warnings and the plan need no history

    say("Fetching past weather")
    daily, note = outlook.history(request.lat, request.lon, today, elevation)
    if daily is not None and request.height_m is None:
        note += " The height is estimated from air pressure: add your farm height under Advanced for a better fit."
    facts = []
    if daily is None:
        result["history"] = {"from": None, "to": None, "note": note, "decades": []}
    else:
        for day in result["days"]:
            day["normal"] = outlook.normals(daily, date.fromisoformat(day["date"]))
        result["month"] = outlook.month_ahead(daily, today, limits["frost_c"], limits["heat_c"])
        result["history"] = {
            "from": str(daily.index[0].date()), "to": str(daily.index[-1].date()), "note": note,
            "decades": outlook.trends(daily, limits["frost_c"], limits["heat_c"], request.lat < 0)}
        recent = daily["rain"][daily.index >= pd.Timestamp(today) - timedelta(days=30)]
        usual = [p["rain"].sum() for p in outlook._past_windows(daily, today - timedelta(days=30), 30)]
        if len(recent) >= 25 and len(usual) >= 5:
            facts.append(f"Rain in the last 30 days was {recent.sum():.0f} mm; "
                         f"the average for these dates is {sum(usual) / len(usual):.0f} mm")
    later = coming.iloc[2:]  # the rules look 48 hours ahead; tell the model about the rest
    if len(later):
        facts.append(f"Days 3 to {len(coming)}: lows down to {later['tmin'].min():.0f} °C, "
                     f"highs up to {later['tmax'].max():.0f} °C, {later['rain'].sum():.0f} mm rain")
    say("Ranking today's activities")
    result["today"] = today_decisions(block, hourly, facts, now)
    job["result"] = clean(result)


def work(job, request):
    try:
        analyse(job, request)
        job.update(status="done", progress="")
    except StageNeeded as error:
        job.update(status="error", error=str(error))
    except urllib.error.HTTPError as error:
        log.warning("weather request failed: %s", why(error))
        job.update(status="error", error=openweather_problem(error))
    except Exception as error:
        log.error("analysis failed\n%s", redact(traceback.format_exc()))
        job.update(status="error", error=f"Analysis failed ({why(error)}).")


@app.get("/health")
def health():
    ready = setting("OPENWEATHER_API_KEY") is not None
    return JSONResponse({"status": "ok" if ready else "no weather key"}, 200 if ready else 503)


@app.get("/api/places")
def places(q: str = Query(min_length=2, max_length=120)):
    try:
        return outlook.find_places(q, None if outlook.parse_coordinates(q) else openweather_key())
    except StageNeeded as error:
        raise HTTPException(503, str(error))
    except Exception as error:
        log.warning("place search failed: %s", why(error))
        raise HTTPException(502, f"Place search failed ({why(error)}). Enter coordinates instead.")


@app.get("/api/options")
def options():
    return {"crops": list(rules.load_crops()), "calendar": list(outlook.CALENDAR), "stages": sorted(rules.STAGES)}


@app.post("/api/crops")
def add_crop(crop: Crop):
    key = "_".join(crop.name.upper().split())
    if rules.built_in(key):
        raise HTTPException(409, "That crop is already built in.")
    try:
        rules.add_crop(key, crop.heat_c, crop.frost_c, crop.humid_pct)
    except ValueError:
        raise HTTPException(409, "No room for more crops.")
    return {"id": key}


@app.post("/api/analyses")
def start(request: Request):
    if sum(job["status"] == "running" for job in jobs.values()) >= RUNNING:
        raise HTTPException(429, "The server is busy. Try again in a minute.")
    finished = [k for k, job in jobs.items() if job["status"] != "running"]
    for old in finished[:max(0, len(jobs) - 29)]:
        del jobs[old]
    key = uuid.uuid4().hex
    jobs[key] = {"status": "running", "progress": "Starting", "result": None, "error": None}
    threading.Thread(target=work, args=(jobs[key], request), daemon=True).start()
    return {"id": key}


@app.get("/api/analyses/{key}")
def status(key: str):
    if key not in jobs:
        raise HTTPException(404, "Unknown analysis. Start it again.")
    return jobs[key]


app.mount("/", StaticFiles(directory=rules.ROOT / "static", html=True))

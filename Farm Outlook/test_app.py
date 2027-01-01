"""python -m pytest test_app.py -q  (no network, no Gemini)"""
import json
import os
import shutil
import subprocess
import threading
import subprocess
import time
import urllib.error
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import gemini
import outlook
import rules
import server

LIMITS = rules.load_crops()["BLUEBERRY"]
client = TestClient(server.app)


def daily(start="1990-01-01", end="2026-12-31", tmin=5.0, tmax=15.0, rain=1.0):
    index = pd.date_range(start, end, freq="D")
    return pd.DataFrame({"tmax": tmax, "tmin": tmin, "rain": rain, "wind": 10.0, "rh": 60.0}, index=index)


def test_coordinates():
    assert outlook.parse_coordinates("29.41, 79.58") == (29.41, 79.58)
    assert outlook.parse_coordinates("-33.9 18.4") == (-33.9, 18.4)
    assert outlook.parse_coordinates("95, 10") is None and outlook.parse_coordinates("Nainital") is None


def test_chill_estimate():
    hours = outlook.chill_hours(pd.DataFrame({"tmax": [5.0, 20.0, 12.2], "tmin": [0.0, 10.0, 2.2]}))
    assert list(hours.round()) == [24, 0, 12]


def test_normals_and_month():
    table = daily()
    assert outlook.normals(table, date(2027, 1, 1))["tmin"] == 5.0
    month = outlook.month_ahead(table, date(2027, 1, 1), 2, 32)
    assert month["rain"] == 30.0 and month["frost_chance"] == 0.0 and month["years"] == 30
    assert outlook.normals(daily("2025-01-01"), date(2027, 1, 1)) is None


def test_plan():
    days = daily("2027-01-01", "2027-01-16", tmin=-1.0, rain=0.0)
    titles = [i["title"] for i in outlook.plan(days, set(), ["FLOWERING"] * 16, LIMITS)]
    assert "Protect against frost" in titles and "No spraying while flowering" in titles
    assert "Plan irrigation for a dry week" in titles
    titles = [i["title"] for i in outlook.plan(days, {date(2027, 1, 2)}, ["DORMANCY"] * 16, LIMITS)]
    assert "Protect against frost" not in titles and "Spray windows this week" in titles


def test_trends_complete_years_only():
    result = outlook.trends(daily("2019-06-01", "2021-12-31"), 2, 32)
    assert [(d["decade"], d["years"]) for d in result] == [(2020, 2)]


def test_bad_requests():
    good = {"name": "x", "lat": 29.4, "lon": 79.5, "crop": "APPLE"}
    for change in ({"lat": 200}, {"crop": "DURIAN"}, {"stage": "NAP"}, {"last_spray": "2999-01-01"}):
        assert client.post("/api/analyses", json=good | change).status_code == 422


def test_full_analysis(monkeypatch):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    index = pd.date_range(now.date() - timedelta(days=30), periods=46 * 24, freq="h")
    hourly = pd.DataFrame({"temperature_2m": 10.0, "relative_humidity_2m": 60.0, "precipitation": 0.0,
                           "wind_speed_10m": 5.0}, index=index)
    monkeypatch.setattr(outlook, "forecast", lambda lat, lon, key: (hourly, timedelta(0), 2000.0, None))
    monkeypatch.setattr(outlook, "history", lambda lat, lon, today, elevation: (daily(), "test data"))
    monkeypatch.setattr(gemini, "api_key", lambda path, wanted="GEMINI_API_KEY": "k" if "WEATHER" in wanted else None)
    key = client.post("/api/analyses", json={"name": "Here", "lat": 31.1, "lon": 77.17, "crop": "APPLE", "open_issue": True}).json()["id"]
    for _ in range(100):
        job = client.get(f"/api/analyses/{key}").json()
        if job["status"] != "running":
            break
        time.sleep(0.05)
    assert job["status"] == "done", job["error"]
    result = job["result"]
    assert result["stage_estimated"] and result["history"]["decades"] and result["days"][0]["normal"]
    assert result["today"]["facts"] and "Gemini" in result["today"]["note"]
    assert any("pest" in i["title"] for i in result["plan"])


def test_plan_under_cover():
    days = daily("2027-01-01", "2027-01-16", tmin=-1.0, rain=25.0)
    items = outlook.plan(days, set(), ["FLOWERING"] * 16, LIMITS, protected=True)
    text = " ".join(i["detail"] for i in items)
    assert "check inside temperature" in text and "hold irrigation" not in text
    dry = daily("2027-01-01", "2027-01-16", rain=0.0)
    assert not any("irrigation" in i["title"] for i in outlook.plan(dry, set(), ["DORMANCY"] * 16, LIMITS, protected=True))


def test_plan_follows_each_days_stage():
    days = daily("2027-03-30", "2027-04-04", tmin=10.0)
    stages = ["BUD_BREAK"] * 2 + ["FLOWERING"] * 4
    everyday = {d.date() for d in days.index}
    items = {i["title"]: i["dates"] for i in outlook.plan(days, everyday, stages, LIMITS)}
    assert items["Spray windows this week"] == ["2027-03-30", "2027-03-31"]
    assert items["No spraying while flowering"][0] == "2027-04-01"


def test_spray_near_harvest_mentions_interval():
    days = daily("2027-05-01", "2027-05-07", tmin=10.0)
    items = outlook.plan(days, {days.index[0].date()}, ["HARVESTING"] * 7, LIMITS)
    assert any("pre-harvest interval" in i["detail"] for i in items)


def test_past_hours_of_today_are_left_out():
    index = pd.date_range("2027-01-01", periods=48, freq="h")
    hourly = pd.DataFrame({"temperature_2m": 10.0, "relative_humidity_2m": 60.0, "precipitation": 0.0,
                           "wind_speed_10m": 5.0}, index=index)
    hourly.loc["2027-01-01 05:00", "temperature_2m"] = -3.0
    rest = outlook.remaining(outlook.to_daily(hourly), hourly, datetime(2027, 1, 1, 16))
    assert rest["tmin"].iloc[0] == 10.0 and len(rest) == 2


def weather(**values):
    index = pd.date_range("2027-05-01", periods=72, freq="h")
    base = {"temperature_2m": 15.0, "relative_humidity_2m": 60.0, "precipitation": 0.0, "wind_speed_10m": 5.0}
    return pd.DataFrame(base | values, index=index)


def assess(block, **values):
    return rules.assess(block, weather(**values), rules.load_crops(), datetime(2027, 5, 1, 6))


def test_frost_warning_and_protected_wording():
    cold = assess(rules.Block("APPLE", "FLOWERING"), temperature_2m=-2.0)
    assert "Frost risk" in cold.warnings[0] and "frost protection" in cold.allowed and "spray" not in cold.allowed
    covered = assess(rules.Block("APPLE", "FLOWERING", protected=True), temperature_2m=-2.0)
    assert "check inside temperature" in covered.warnings[0]


def test_harvest_blocked_by_lockout():
    assert "harvest" in assess(rules.Block("BLUEBERRY", "HARVESTING")).allowed
    sprayed = assess(rules.Block("BLUEBERRY", "HARVESTING", last_spray=date(2027, 4, 30)))
    assert "harvest" not in sprayed.allowed and "lockout" in sprayed.warnings[-1]
    locked = rules.Block("BLUEBERRY", "HARVESTING", lockout_end=date(2027, 5, 3))
    assert "harvest" not in assess(locked).allowed


def test_missing_forecast_is_refused():
    with pytest.raises(ValueError):
        assess(rules.Block("APPLE", "DORMANCY"), temperature_2m=float("nan"))


def test_gemini_ranking_sends_no_place():
    sent = {}

    def send(body, key):
        sent.update(body)
        return {"answers": {name: {"score": 2, "confidence": 0.9} for name in body["questions"]}}

    ranked = gemini.rank(rules.Block("APPLE", "DORMANCY"), assess(rules.Block("APPLE", "DORMANCY")), "k", send)
    assert gemini.shown(ranked) and "Crop: APPLE" in sent["input"]


def test_month_guess_only_in_north_indian_hills():
    assert outlook.in_north_hills(31.1, 77.17, 2200)
    assert not outlook.in_north_hills(28.6, 77.2, 220) and not outlook.in_north_hills(-33.9, 18.4, 900)


def test_other_places_must_pick_a_stage(monkeypatch):
    monkeypatch.setattr(gemini, "api_key", lambda *a: "k")
    monkeypatch.setattr(outlook, "forecast", lambda lat, lon, key: (pd.DataFrame(), timedelta(0), 100.0, None))
    job = {}
    server.work(job, server.Request(name="x", lat=-33.9, lon=18.4, crop="APPLE"))
    assert job["status"] == "error" and "growth stage" in job["error"]


def test_southern_winter_chill():
    table = daily("2019-01-01", "2020-12-31")
    table.loc[table.index.month == 7, ["tmax", "tmin"]] = 3.0
    north, south = (outlook.trends(table, 2, 32, s)[0]["chill"] for s in (False, True))
    assert south > north + 500


def test_no_spray_day_with_heavy_rain():
    days = daily("2027-05-01", "2027-05-07", rain=0.0)
    days.iloc[1, days.columns.get_loc("rain")] = 40
    sprays = {days.index[1].date(), days.index[2].date()}
    items = {i["title"]: i["dates"] for i in outlook.plan(days, sprays, ["VEGETATIVE"] * 7, LIMITS)}
    assert items["Spray windows this week"] == ["2027-05-03"]
    assert "spray" not in assess(rules.Block("APPLE", "VEGETATIVE"), precipitation=[0.0] * 20 + [40.0] + [0.0] * 51).allowed


def test_active_lockout_is_announced():
    held = assess(rules.Block("BLUEBERRY", "HARVESTING", last_spray=date(2027, 4, 30), lockout_end=date(2027, 5, 6)))
    assert any("do not pick" in w and "6 May" in w for w in held.warnings)


def test_headline_puts_warnings_first():
    script = """
    const src = require("fs").readFileSync("static/app.js", "utf8");
    const listing = (w) => w.join(", "), date = (d) => d;
    const t = require("./static/i18n.js").translator({});
    eval(src.slice(src.indexOf("function headline"), src.indexOf("function answer")));
    const today = (activities, warnings) => ({ activities, warnings, note: null });
    console.log(headline({ plan: [], today: today([{ name: "scout", score: 1 }], ["Frost risk"]) }));
    console.log(headline({ plan: [{ severity: "critical", title: "Protect against frost", dates: ["2027-01-02"] }],
      today: today([], []) }));
    """
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, cwd=rules.ROOT, check=True).stdout
    assert out.splitlines()[0].startswith("Act on the warning") and "Protect against frost" in out.splitlines()[1]


def test_added_crop(monkeypatch, tmp_path):
    monkeypatch.setattr(rules, "CUSTOM", tmp_path / "custom.json")
    crop = {"name": "Passion fruit", "heat_c": 34, "frost_c": 3, "humid_pct": 80}
    assert client.post("/api/crops", json=crop).json() == {"id": "PASSION_FRUIT"}
    assert rules.load_crops()["PASSION_FRUIT"]["heat_c"] == 34
    assert "PASSION_FRUIT" in client.get("/api/options").json()["crops"]
    assert server.Request(name="x", lat=31, lon=77, crop="PASSION_FRUIT").crop == "PASSION_FRUIT"
    for change in ({"name": "Apple"}, {"name": "<b>"}, {"frost_c": 40}, {"heat_c": 500}):
        assert client.post("/api/crops", json=crop | change).status_code in (409, 422)


def test_added_crop_needs_a_stage(monkeypatch, tmp_path):
    monkeypatch.setattr(gemini, "api_key", lambda *a: "k")
    monkeypatch.setattr(rules, "CUSTOM", tmp_path / "custom.json")
    rules.add_crop("KIWI", 35, 0, 85)
    monkeypatch.setattr(outlook, "forecast", lambda lat, lon, key: (pd.DataFrame(), timedelta(0), 2000.0, None))
    job = {}
    server.work(job, server.Request(name="x", lat=31.1, lon=77.17, crop="KIWI"))
    assert job["status"] == "error" and "growth stage" in job["error"]


def test_current_weather_and_next_hours():
    index = pd.date_range("2027-01-01", periods=48, freq="h")
    hourly = pd.DataFrame({"temperature_2m": 10.0, "relative_humidity_2m": 60.0, "precipitation": 0.0,
                           "wind_speed_10m": 5.0, "apparent_temperature": 8.0, "weather_code": 0}, index=index)
    hourly.loc["2027-01-01 14:00", "weather_code"] = 61
    hours, codes = server.sky(hourly, datetime(2027, 1, 1, 9, 40))
    assert hours[0]["feels"] == 8.0 and hours[0]["hour"] == 9 and len(hours) == 24 and codes["2027-01-01"] == 61


def reading(dt, temp, rain=0.0, condition=800):
    return {"dt": dt, "main": {"temp": temp, "feels_like": temp - 2, "humidity": 60, "sea_level": 1017, "grnd_level": 852},
            "wind": {"speed": 2.0}, "weather": [{"id": condition}], "rain": {"3h": rain}}


def test_openweather_forecast_becomes_hourly():
    start = int(datetime(2027, 1, 1, 12, tzinfo=timezone.utc).timestamp())
    asked = []

    def get(url):
        asked.append(url)
        if "/forecast?" in url:
            return json.dumps({"city": {"timezone": 19800}, "list": [reading(start, 10), reading(start + 10800, 16, 3.0, 501)]})
        return json.dumps(reading(start - 3600, 8))

    hourly, offset, height, now = outlook.forecast(31.1, 77.17, "k", get)
    assert offset == timedelta(seconds=19800) and 1400 < height < 1550 and "appid=k" in asked[0]
    at = lambda hour, minute=30: hourly.loc[datetime(2027, 1, 1, hour, minute).replace(minute=0)]
    assert at(19)["temperature_2m"] > at(18)["temperature_2m"]  # between the two readings
    assert round(hourly["precipitation"].sum(), 2) == 3.0 and hourly["precipitation"].max() == 1.0
    assert set(hourly["weather_code"]) == {0, 61} and at(19)["wind_speed_10m"] == 7.2
    assert now["temp"] == 8 and now["hour"] == 16


def test_history_from_nasa_corrected_for_height(monkeypatch, tmp_path):
    monkeypatch.setattr(outlook, "CACHE", tmp_path)
    values = {"20200101": 20.0, "20200102": -999.0}
    reply = json.dumps({"geometry": {"coordinates": [2, 1, 1000]}, "properties": {"parameter": {
        name: values for name in ("T2M_MAX", "T2M_MIN", "PRECTOTCORR", "WS10M_MAX", "RH2M")}}})
    monkeypatch.setattr(outlook, "_get", lambda url, timeout=30: reply)
    table, note = outlook.history(1.0, 2.0, date(2027, 1, 1), 2000)
    assert len(table) == 1 and table["tmax"].iloc[0] == 13.5 and "2000 m" in note
    # the saved copy is unadjusted, so another height applies at once
    assert outlook.history(1.0, 2.0, date(2027, 1, 1), 1000)[0]["tmax"].iloc[0] == 20

    def down(url, timeout=30):
        raise TimeoutError

    monkeypatch.setattr(outlook, "_get", down)
    os.utime(tmp_path / "1.000_2.000" / "nasa_raw.csv", (time.time() - 13 * 3600,) * 2)
    assert len(outlook.history(1.0, 2.0, date(2027, 1, 1), 2000)[0]) == 1  # the saved copy
    table, note = outlook.history(5.0, 6.0, date(2027, 1, 1), 2000)
    assert table is None and "did not answer" in note


def test_town_with_state(monkeypatch):
    monkeypatch.setattr(outlook, "_get", lambda url, timeout=30: json.dumps([
        {"name": "Shimla", "state": "Rajasthan", "country": "IN", "lat": 1, "lon": 2},
        {"name": "Shimla", "state": "Himachal Pradesh", "country": "IN", "lat": 3, "lon": 4}]))
    assert [p["lat"] for p in outlook.find_places("Shimla, Himachal", "k")] == [3]
    assert outlook.find_places("31.1, 77.17", None)[0]["detail"] == "Coordinates"


def test_refused_key_is_explained_without_leaking_it(monkeypatch):
    def refuse(lat, lon, key):
        raise urllib.error.HTTPError("https://x?appid=SECRET", 401, "no", {}, None)

    monkeypatch.setattr(gemini, "api_key", lambda *a: "SECRET")
    monkeypatch.setattr(outlook, "forecast", refuse)
    job = {}
    server.work(job, server.Request(name="x", lat=31.1, lon=77.17, crop="APPLE"))
    assert "OpenWeather refused the key" in job["error"] and "SECRET" not in job["error"]


def test_current_reading_counts_today():
    ahead = pd.DataFrame({"tmax": [8.0, 20.0], "tmin": [5.0, 6.0]}, index=pd.date_range("2027-01-01", periods=2))
    hours = [{"hour": 16, "temp": 8.0, "rain": 0.0}]
    server.with_current(ahead, hours, {"hour": 16, "temp": 10.0, "code": 0}, date(2027, 1, 1))
    assert ahead["tmax"].tolist() == [10.0, 20.0] and ahead["tmin"].tolist() == [5.0, 6.0]
    assert hours[0]["temp"] == 10.0 and hours[0]["rain"] == 0.0


def test_farm_height_replaces_the_estimate(monkeypatch):
    seen = []
    index = pd.date_range(datetime.now(timezone.utc).date(), periods=120, freq="h")
    hourly = pd.DataFrame({"temperature_2m": 10.0, "relative_humidity_2m": 60.0, "precipitation": 0.0,
                           "wind_speed_10m": 5.0}, index=index)
    monkeypatch.setattr(gemini, "api_key", lambda path, wanted="GEMINI_API_KEY": "k" if "WEATHER" in wanted else None)
    monkeypatch.setattr(outlook, "forecast", lambda lat, lon, key: (hourly, timedelta(0), 1400.0, None))
    monkeypatch.setattr(outlook, "history", lambda lat, lon, today, elevation: seen.append(elevation) or (None, "n"))
    job = {}
    server.work(job, server.Request(name="x", lat=31.1, lon=77.17, crop="APPLE", height_m=2070))
    assert job["status"] == "done" and seen == [2070]


def test_listed_crops_have_sane_limits():
    crops = rules.load_crops()
    assert len(crops) > 40
    for name, c in crops.items():
        server.Crop(name=name.replace("_", " "), heat_c=c["heat_c"], frost_c=c["frost_c"], humid_pct=c["humid_pct"])


def test_server_text_has_hindi():
    """Every sentence the server can send about a plan or warning must be in static/hi.json."""
    index = pd.date_range("2027-01-01", periods=16)
    days = pd.DataFrame({"tmax": 45.0, "tmin": -5.0, "rain": 30.0, "wind": 5.0, "rh": 95.0}, index=index)
    dry = days.assign(rain=0.0)
    limits = rules.load_crops()["BLUEBERRY"]
    sprays = {d.date() for d in index}
    texts = []
    for table, sprayable, stage, protected in ((days, set(), "FLOWERING", False), (days, sprays, "RIPENING", True),
                                               (dry, sprays, "RIPENING", False)):
        for item in outlook.plan(table, sprayable, [stage] * 16, limits, protected):
            texts += [item["title"], item["detail"]]
    hours = pd.date_range("2027-01-01", periods=72, freq="h")
    weather = pd.DataFrame({"temperature_2m": [-5.0, 45.0] * 36, "precipitation": 1.0, "wind_speed_10m": 30.0,
                            "relative_humidity_2m": 95.0}, index=hours)
    for protected in (False, True):
        block = rules.Block("BLUEBERRY", "RIPENING", protected, True, date(2026, 12, 30), date(2026, 12, 30), None)
        a = rules.assess(block, weather, rules.load_crops(), datetime(2027, 1, 1, 8))
        texts += a.facts + a.warnings
    block.lockout_end = date(2027, 1, 5)
    texts += rules.assess(block, weather, rules.load_crops(), datetime(2027, 1, 1, 8)).warnings
    texts += ["Check the open pest or disease issue", "Scout the affected plants and decide on treatment.",
              "Rain in the last 30 days was 4 mm; the average for these dates is 40 mm",
              "Today's jobs are not ranked: no Gemini key is set up. Warnings and decisions still apply.",
              "Gemini could not rank today's jobs (HTTP 429). Warnings and decisions still apply.",
              "Pick the growth stage. There is no month calendar for this crop.",
              "Pick the growth stage. Guessing it from the month only works in the north Indian hills.",
              "Add OPENWEATHER_API_KEY to the .env file to fetch weather.",
              "OpenWeather refused the key. A new key can take a couple of hours to start working.",
              "OpenWeather's free limit is reached for now. Try again in a few minutes.",
              "The weather could not be fetched (HTTP 500).", "Analysis failed (KeyError).",
              "Place search failed (TimeoutError). Enter coordinates instead.",
              "Fetching the forecast from OpenWeather", "Fetching past weather", "Ranking today's activities", "Starting",
              "That crop is already built in.", "NASA's weather service did not answer, so there is no past weather. Run again later.",
              "Past weather is from NASA POWER, a coarse grid, adjusted to a height of 1469 m. Treat it as rough: hill nights "
              "can read a few degrees warm, so frost is undercounted. NASA did not answer, so this is an older saved copy. "
              "The height is estimated from air pressure: add your farm height under Advanced for a better fit."]
    block.rain_24h = 25
    wet = rules.assess(block, weather, rules.load_crops(), datetime(2027, 1, 1, 8))
    texts += wet.facts + wet.warnings + ["Check drainage after heavy rain",
                                        "Open drains, look for standing water and hold irrigation."]
    texts += ["Days 3 to 5: lows down to -2 °C, highs up to 20 °C, 12 mm rain", "The server is busy. Try again in a minute.",
              "Too many requests. Wait a minute and try again.", "No room for more crops.", "Sign in to use this app."]
    texts += rules.ACTIVITIES + gemini.LABELS + [s.replace("_", " ").capitalize() for s in list(rules.STAGES) + list(rules.load_crops())]
    script = ("const {translator}=require('./static/i18n.js');const t=translator(require('./static/hi.json'));"
              "const q=JSON.parse(require('fs').readFileSync(0,'utf8'));"
              "console.log(JSON.stringify(q.filter(s=>!/[\u0900-\u097F]/.test(t(s))||/[A-Za-z]{3,} [a-z]{3,} [a-z]{3,}/.test(t(s)))))")
    run = subprocess.run(["node", "-e", script], input=json.dumps(texts), capture_output=True, text=True, encoding="utf-8",
                         cwd=rules.ROOT, check=True)
    assert json.loads(run.stdout) == []


def test_vegetables_get_frost_warnings_while_leafy():
    days = pd.DataFrame({"tmax": 15.0, "tmin": -3.0, "rain": 0.0, "wind": 5.0, "rh": 50.0},
                        index=pd.date_range("2027-01-01", periods=5))
    hours = pd.DataFrame({"temperature_2m": -3.0, "precipitation": 0.0, "wind_speed_10m": 5.0,
                          "relative_humidity_2m": 50.0}, index=pd.date_range("2027-01-01", periods=72, freq="h"))
    crops = rules.load_crops()
    for crop, stage, warned in (("TOMATO", "VEGETATIVE", True), ("TOMATO", "NURSERY", True),
                                ("APPLE", "VEGETATIVE", False), ("APPLE", "FLOWERING", True), ("PEACH", "DORMANCY", False)):
        titles = [p["title"] for p in outlook.plan(days, set(), [stage] * 5, crops[crop])]
        assert ("Protect against frost" in titles) == warned, (crop, stage)
        warnings = rules.assess(rules.Block(crop, stage), hours, crops, datetime(2027, 1, 1, 8)).warnings
        assert any("Frost" in w for w in warnings) == warned, (crop, stage)


def test_not_a_number_is_refused_not_a_crash():
    body = '{"name": "x", "lat": 31, "lon": 77, "crop": "APPLE", "height_m": NaN}'
    assert client.post("/api/analyses", content=body, headers={"Content-Type": "application/json"}).status_code == 422


def test_other_sites_cannot_post_without_a_preflight(monkeypatch, tmp_path):
    monkeypatch.setattr(rules, "CUSTOM", tmp_path / "custom.json")
    body = '{"name": "Zzz", "heat_c": 30, "frost_c": 1, "humid_pct": 85}'
    for headers in ({"Content-Type": "text/plain"}, {}):
        assert client.post("/api/crops", content=body, headers=headers).status_code == 422
    assert not (tmp_path / "custom.json").exists()


def test_rain_already_fallen_counts_for_spray_and_drainage(monkeypatch):
    now = datetime.now(timezone.utc).replace(tzinfo=None, minute=0, second=0, microsecond=0)
    hours = pd.date_range(now.date(), periods=120, freq="h")
    hourly = pd.DataFrame({"temperature_2m": 15.0, "relative_humidity_2m": 60.0, "precipitation": 0.0,
                           "wind_speed_10m": 5.0}, index=hours)
    morning = datetime(now.year, now.month, now.day, 8)
    for fallen, wet in ((None, False), (5.0, False), (25.0, True)):
        a = rules.assess(rules.Block("APPLE", "VEGETATIVE", rain_24h=fallen), hourly, rules.load_crops(), morning)
        assert ("spray" in a.allowed) != wet
        assert any("last 24 hours" in w for w in a.warnings) == wet
        assert any("last 24 hours" in f for f in a.facts) == (fallen is not None)

    monkeypatch.setattr(gemini, "api_key", lambda path, wanted="GEMINI_API_KEY": "k" if "WEATHER" in wanted else None)
    monkeypatch.setattr(outlook, "forecast", lambda lat, lon, key: (hourly, timedelta(0), 2000.0, None))
    monkeypatch.setattr(outlook, "history", lambda *a: (None, "n"))
    monkeypatch.setattr(outlook, "spray_days", lambda hourly, now: set(hours.date))
    job = {}
    server.work(job, server.Request(name="x", lat=31.1, lon=77.17, crop="APPLE", stage="VEGETATIVE", rain_24h=25))
    plan = {p["title"]: p for p in job["result"]["plan"]}
    assert "Check drainage after heavy rain" in plan and "Plan irrigation for a dry week" not in plan
    assert str(now.date()) not in plan["Spray windows this week"]["dates"] and job["result"]["rain_24h"] == 25
    assert client.post("/api/analyses", json={"name": "x", "lat": 31, "lon": 77, "crop": "APPLE", "rain_24h": -1}).status_code == 422


@pytest.fixture(autouse=True)
def no_limits_carried_over():
    getattr(server, "hits", {}).clear()


def test_password_protects_everything_but_health(monkeypatch):
    monkeypatch.setattr(server, "PASSWORD", "a-long-password")
    monkeypatch.setattr(gemini, "api_key", lambda path, wanted="GEMINI_API_KEY": "k")
    assert client.get("/").status_code == client.get("/api/options").status_code == 401
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/api/options", auth=("any", "wrong")).status_code == 401
    assert client.get("/api/options", auth=("any", "a-long-password")).status_code == 200
    for _ in range(20):
        client.get("/api/options", auth=("any", "guess"))
    assert client.get("/api/options", auth=("any", "a-long-password")).status_code == 429


def test_public_server_needs_a_password():
    for hosts, password, required in (("farm.example.com", None, False), ("", None, True), ("", "short", False)):
        with pytest.raises(RuntimeError):
            server.settings(hosts, password, required)
    assert "farm.example.com" in server.settings("farm.example.com", "a-long-password", False)
    assert server.settings("", None, False) == ["localhost", "127.0.0.1", "testserver"]


def test_limits_headers_and_built_in_crops(monkeypatch, tmp_path):
    monkeypatch.setattr(rules, "CUSTOM", tmp_path / "custom.json")
    crop = {"name": "Tomato", "heat_c": 30, "frost_c": 1, "humid_pct": 85}
    assert client.post("/api/crops", json=crop).status_code == 409
    assert [client.post("/api/crops", json=crop).status_code for _ in range(5)][-1] == 429
    page = client.get("/")
    assert "default-src 'self'" in page.headers["content-security-policy"] and page.headers["x-content-type-options"] == "nosniff"
    assert client.post("/api/analyses", content="x" * 20000).status_code == 413
    monkeypatch.setattr(server, "jobs", {str(i): {"status": "running"} for i in range(server.RUNNING)})
    assert client.post("/api/analyses", json={"name": "x", "lat": 31, "lon": 77, "crop": "APPLE"}).status_code == 429


def test_log_never_holds_a_key():
    assert server.redact("GET /x?lat=1&appid=SECRET&z=1 key=OTHER") == "GET /x?lat=1&appid=***&z=1 key=***"


def test_old_places_leave_the_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(outlook, "CACHE", tmp_path)
    monkeypatch.setattr(outlook, "PLACES_KEPT", 2)
    table = daily().assign(grid_m=100.0)
    monkeypatch.setattr(outlook, "_nasa", lambda *a: table)
    for lat in (1, 2, 3):
        outlook.history(lat, 0, date(2027, 1, 1), 100)
        os.utime(tmp_path / f"{lat:.3f}_0.000", (lat, lat))
    outlook.history(4, 0, date(2027, 1, 1), 100)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["3.000_0.000", "4.000_0.000"]

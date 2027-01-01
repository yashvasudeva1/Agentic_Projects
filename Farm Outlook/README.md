# Weather and crop decisions

Enter a place or coordinates and a crop (46 listed, or add your own). You get today's jobs, the coming 5 days
against what is usual, the decisions ahead, and how the weather there has changed, mostly as charts.

## Run

    python -m venv .venv
    .venv\Scripts\activate        (macOS or Linux: source .venv/bin/activate)
    pip install -r requirements.txt
    python -m uvicorn server:app --port 8100

Then open http://localhost:8100. Copy `.env.example` to `.env` and add an OpenWeather key (needed). Add a Gemini
key to rank today's jobs (optional).

## Put it on a server

    docker build -t farm-outlook .
    docker run -d --restart unless-stopped -p 127.0.0.1:8100:8100 -v farm-data:/data \
      -e OPENWEATHER_API_KEY -e GEMINI_API_KEY -e APP_PASSWORD -e ALLOWED_HOSTS=farm.example.com farm-outlook

- Put HTTPS in front (your host's load balancer, or a proxy such as Caddy). Without it the password travels readable.
- The browser asks for a name and password: any name, and `APP_PASSWORD`.
- Behind a proxy, set `FORWARDED_ALLOW_IPS` to the proxy's address, or everyone shares one rate limit.
- Health check: `/health` answers 200, or 503 when the weather key is missing. Errors go to the container log.
- Run one copy with one worker: jobs and rate limits are kept in memory.
- Added crops and saved past weather are in `/data`. Back up `custom_crops.json`.
- To roll back: tag each build (`-t farm-outlook:1`) and run the previous tag.

## In the app

- Crops: type a name and the list completes it; a name that is not listed can be added with its own limits.
- Advanced: growth stage, open field or polyhouse, farm height, irrigation and spray dates, open pest issue.
- Languages: English and Hindi. To add one, copy `static/hi.json`, translate the values, and add its button in
  `static/index.html`. The limits of crops other than the first four are rough typical values, not verified.

## Test

    python -m pytest test_app.py -q

## Limits

- Forecast, current weather and place search: OpenWeather's free plan. 5 days, a reading every 3 hours.
- Past weather: NASA POWER (free, from 1981), because OpenWeather sells history separately. It is a coarse grid.
- The free plan gives no total of rain already fallen: enter it in "Rain in the last 24 hours". From 20 mm it
  stops spraying today and raises a drainage check.
- One shared password, no separate accounts. Limits a minute per address: 10 analyses, 30 searches, 5 new crops.
- Crop thresholds in `crops.json` and the stage calendar (north Indian hills) are not field-verified.
- Gemini receives crop, stage and weather facts only. OpenWeather and NASA receive the coordinates.

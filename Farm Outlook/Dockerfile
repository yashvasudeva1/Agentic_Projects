FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py rules.py outlook.py gemini.py crops.json ./
COPY static static
RUN useradd --system app && mkdir /data && chown app /data
USER app
ENV DATA_DIR=/data REQUIRE_PASSWORD=1 PORT=8100 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8100
HEALTHCHECK CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health')"
# one worker only: jobs and rate limits live in memory
CMD exec uvicorn server:app --host 0.0.0.0 --port "$PORT"

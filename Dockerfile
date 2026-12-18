# NOT BUILT in the environment this project was developed in (no Docker daemon there). See README, "What was not run".
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir fastapi pydantic uvicorn httpx
COPY flagd ./flagd
RUN useradd --create-home app && mkdir /data && chown app /data
USER app
ENV FLAGD_DB=/data/flags.sqlite
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=2s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"
CMD ["uvicorn", "flagd.api:app_from_env", "--factory", "--host", "0.0.0.0", "--port", "8000"]

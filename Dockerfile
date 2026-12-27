FROM python:3.12-slim-bookworm AS weights
COPY models /models
RUN python /models/prepare.py

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HUB_OFFLINE=1 NEUTTS_TELEMETRY=0 OPENBLAS_NUM_THREADS=1
WORKDIR /app
RUN pip install --no-cache-dir --only-binary=:all: neutts==2.0.0 Flask==3.1.3 waitress==3.0.2 \
    && install -d -m 700 -o 10001 -g 10001 /data
COPY --from=weights /models /models
COPY app.py engine.py ./
COPY static ./static
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=20s --start-period=10s --timeout=5s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"]
CMD ["python", "app.py"]

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    NISABA_HOME=/app NISABA_VAR_DIR=/data YOLO_CONFIG_DIR=/tmp/ultralytics MPLCONFIGDIR=/tmp/matplotlib
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY params.yaml LICENSE README.md ./
COPY nisaba ./nisaba
COPY ui ./ui
COPY scripts ./scripts
COPY data ./data
COPY models ./models
COPY artifacts/models ./artifacts/models
COPY reports ./reports

# Fails the build if a required model file is missing or altered.
RUN python -c "from nisaba import registry; import sys; s = registry.status_all(verify_hash=True); \
bad = [m['name'] for m in s if not m['ok'] and not m['optional']]; sys.exit(f'bad model files: {bad}' if bad else 0)" \
 && python -c "from nisaba.ml import model, train; model.load(train.BUNDLE)"

# Shown by /health, on the dashboard and checked by scripts/deploy.sh.
ARG VERSION=dev
ENV NISABA_VERSION=$VERSION
LABEL org.opencontainers.image.source="https://github.com/NeoAcar/nisaba-mlops" \
      org.opencontainers.image.version=$VERSION \
      org.opencontainers.image.licenses="AGPL-3.0-only"

RUN useradd --uid 1000 --create-home nisaba && mkdir -p /data && chown nisaba /data
USER nisaba
VOLUME ["/data"]
EXPOSE 8000 8501
CMD ["uvicorn", "nisaba.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]

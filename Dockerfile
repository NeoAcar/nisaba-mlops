FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    NISABA_HOME=/app NISABA_VAR_DIR=/data
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY nisaba ./nisaba
COPY ui ./ui
COPY scripts ./scripts
COPY data/demo ./data/demo
COPY artifacts/models ./artifacts/models
COPY reports ./reports

# Fails the build if a pinned model file is missing or altered.
RUN python -c "from nisaba import registry; import sys; s = registry.status_all(verify_hash=True); \
print(s); sys.exit(0 if all(m['ok'] for m in s) else 1)"

VOLUME ["/data"]
EXPOSE 8000 8501
CMD ["uvicorn", "nisaba.api:app", "--host", "0.0.0.0", "--port", "8000"]

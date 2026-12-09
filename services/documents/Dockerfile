# Reuse the pinned UI's document parsers; no model, GPU or remote extraction provider.
FROM ghcr.io/open-webui/open-webui:v0.13.5@sha256:e0dc5a8bf5c71cadf339d1e7b9408b357da75fb2854f82cad57a1609fadf2a22
WORKDIR /extractor
COPY services/documents/app.py services/documents/extract.py ./
ENV PYTHONPATH=/app/backend DATA_DIR=/tmp/webui OFFLINE_MODE=true HF_HUB_OFFLINE=1
ENTRYPOINT ["python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8094", "--no-access-log"]

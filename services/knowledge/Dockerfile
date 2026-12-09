FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY services/knowledge/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY services/knowledge/quotation_summary.py services/knowledge/quotation_tables.py services/knowledge/quotation.py services/knowledge/app.py services/knowledge/quality.py services/knowledge/research.py services/knowledge/context_budget.py services/knowledge/orchestrator.py services/knowledge/media_client.py services/knowledge/media_prepare.py services/knowledge/image_planning.py services/knowledge/attachments.py services/knowledge/routing.py services/knowledge/repository_search.py services/knowledge/runtime_config.py services/knowledge/progress.py services/knowledge/ranking.py services/knowledge/passages.py services/knowledge/provider-schema.json ./
COPY services/contracts/image_plan.py ./
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8090"]

FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
RUN pip install --no-cache-dir fastapi==0.115.12 uvicorn==0.34.2 python-hcl2==7.3.1
COPY tofu /usr/local/bin/tofu
COPY plugins /plugins
COPY app.py normalize.py provider-schema.json /app/
USER 65534:65534
WORKDIR /app
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8092"]

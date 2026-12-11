
FROM python:3.12-slim-bookworm AS builder

WORKDIR /build
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

RUN pip install --no-cache-dir --prefix=/install -r requirements.txt


FROM python:3.12-slim-bookworm AS runtime

WORKDIR /app
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*

COPY --from=builder /install /usr/local

COPY src/ ./src/
COPY artifacts/model.joblib ./artifacts/model.joblib
COPY artifacts/metadata.json ./artifacts/metadata.json
ARG GIT_SHA=local

RUN GIT_SHA="${GIT_SHA}" python -c 'import json,os; p="artifacts/metadata.json"; d=json.load(open(p)); d["model_version"]=os.environ["GIT_SHA"]; open(p,"w").write(json.dumps(d))'
COPY sample_request.json .
RUN useradd --create-home --uid 10001 appuser

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

CMD ["uvicorn", "src.app.main:app", "--host", "0.0.0.0", "--port", "8000"]

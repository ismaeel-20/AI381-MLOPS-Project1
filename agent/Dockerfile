# Build from the repo root: docker build -f agent/Dockerfile --build-arg GIT_SHA=<sha> -t agent:<sha> .
FROM python:3.12-slim-bookworm AS builder

WORKDIR /build
COPY agent/requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt


FROM python:3.12-slim-bookworm AS runtime

WORKDIR /app
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*

COPY --from=builder /install /usr/local
COPY agent/ ./agent/

ARG GIT_SHA=local
ENV GIT_SHA=${GIT_SHA} \
    PYTHONUNBUFFERED=1

RUN useradd --create-home --uid 10001 appuser
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

CMD ["uvicorn", "agent.main:app", "--host", "0.0.0.0", "--port", "8000"]

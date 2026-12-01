# Production container for My-JARVIS (built on Stanford OpenJarvis)
# Designed for Google Cloud Run (serverless, scales to zero, auto-HTTPS)
# and any Docker / Cloudflare Containers runtime.

FROM mirror.gcr.io/library/python:3.12-slim-bookworm AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_SYSTEM_PYTHON=1

RUN apt-get update && \
    apt-get install -y --no-install-recommends ca-certificates curl && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Export pinned lockfile dependencies for server + cloud inference engines.
COPY pyproject.toml uv.lock README.md ./
RUN pip install --no-cache-dir uv && \
    uv export --frozen --no-dev --extra server --extra inference-cloud --no-emit-project > requirements.txt && \
    uv pip install --system --no-deps -r requirements.txt

# Copy OpenJarvis + My-JARVIS source and required wheel metadata assets.
COPY src/ src/
COPY scripts/install scripts/install
COPY deploy/windows deploy/windows
COPY configs/openjarvis/examples configs/openjarvis/examples

# Install OpenJarvis (including my-jarvis CLI & HUD static assets) without re-resolving deps.
ENV SETUPTOOLS_SCM_PRETEND_VERSION=1.0.5
RUN uv pip install --system --no-deps .

# ---- Runtime Stage ----
FROM mirror.gcr.io/library/python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    MY_JARVIS_HOST=0.0.0.0 \
    MY_JARVIS_CLOUD_MODE=true \
    OPENJARVIS_HOME=/data

RUN apt-get update && \
    apt-get install -y --no-install-recommends ca-certificates curl && \
    rm -rf /var/lib/apt/lists/* && \
    groupadd --system --gid 10001 openjarvis && \
    useradd --system --uid 10001 --gid openjarvis \
        --create-home --home-dir /home/openjarvis openjarvis && \
    mkdir -p /data && chown -R openjarvis:openjarvis /data

COPY --from=builder /usr/local /usr/local
COPY --from=builder /app/src /app/src

WORKDIR /app
USER openjarvis

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT}/healthz" || exit 1

ENTRYPOINT ["my-jarvis"]
CMD ["serve"]

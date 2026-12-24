# Build from the repository root: docker build -f apps/api/Dockerfile .
FROM python:3.12-slim AS api
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_ROOT_USER_ACTION=ignore
# The workers use the same user id, so that they can share the storage volume.
RUN useradd --uid 10001 --create-home app && mkdir -p /db /storage && chown app /db /storage
WORKDIR /app
COPY packages/fitcore /src/fitcore
COPY apps/api /app
RUN pip install /src/fitcore /app
USER app
EXPOSE 8000
# One process, because the rate limits are kept in memory.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn --factory fitapi.main:create_app --host 0.0.0.0 --port 8000"]

# Used by `make test` and `make evaluate`.
FROM api AS test
USER root
RUN apt-get update && apt-get install -y --no-install-recommends redis-server procps \
    && rm -rf /var/lib/apt/lists/* \
    && pip install pytest httpx httpx2 "moto[s3]" ruff==0.17.8
WORKDIR /repo
COPY . /repo
ENV PYTHONPATH=/repo/packages/fitcore:/repo/apps/api RUFF_NO_CACHE=true
CMD ["sh", "-c", "ruff check . && ruff format --check . && pytest -q -p no:cacheprovider packages/fitcore apps/api"]

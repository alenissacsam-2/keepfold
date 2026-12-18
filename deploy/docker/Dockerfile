# Keepfold Business team server. Build from the repository root:
#   docker build -f deploy/docker/Dockerfile -t keepfold-business:0.10.0 .
# No secret is baked in. The KMS credential and all data arrive at run time (see docs/HELM.md).
#
# Base images are pinned by digest. Tags are named in the comment above each line. Fill the digests
# with: docker buildx imagetools inspect <tag> --format '{{.Manifest.Digest}}'
# TODO: fill the digest of python:3.14-slim-bookworm (not readable offline).
# TODO: fill the digest of ghcr.io/astral-sh/uv:0.9 (not readable offline).

# ---- build stage: uv builds the core and the ee package into one virtualenv ----
# python:3.14-slim-bookworm
FROM python:3.14-slim-bookworm AS build
# ghcr.io/astral-sh/uv:0.9
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=0 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /src
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
COPY ee ./ee

RUN uv sync --frozen --no-dev --no-editable --all-packages

# ---- run stage ----
# python:3.14-slim-bookworm
FROM python:3.14-slim-bookworm
RUN groupadd --gid 10001 keepfold \
 && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /data/home --shell /usr/sbin/nologin keepfold \
 && mkdir -p /data && chown 10001:10001 /data
COPY --from=build /opt/venv /opt/venv
COPY deploy/docker/merge_team_yaml.py /usr/local/lib/keepfold/merge_team_yaml.py
# One writable volume: /data holds the team root and HOME (the credential file store). The root
# filesystem can be read only; Kubernetes mounts an emptyDir on /tmp.
ENV PATH=/opt/venv/bin:$PATH HOME=/data/home KEEPFOLD_TEAM_ROOT=/data/team PYTHONUNBUFFERED=1
USER 10001:10001
WORKDIR /data
VOLUME ["/data"]
EXPOSE 8443
# The server has no health route. A TCP connect to the HTTPS port shows that it listens.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD ["python", "-c", "import socket; socket.create_connection(('127.0.0.1', 8443), 4).close()"]
ENTRYPOINT ["keepfold", "business"]
CMD ["serve", "/data/team"]

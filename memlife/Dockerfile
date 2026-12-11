# MemLife rerun kit. Build from the REPO ROOT:
#   docker build -f memlife/Dockerfile -t memlife .
#   docker build -f memlife/Dockerfile --build-arg RIVALS="mem0 graphiti" -t memlife-rivals .
# Keepfold and memlife come from this source tree, never from PyPI. No key, token or endpoint
# is baked in; Graphiti's LLM settings are passed at run time (see compose.yaml).

# python:3.14-slim (index digest, linux/amd64 + arm64)
FROM python:3.14-slim@sha256:38252129834048ebaf378a26f982717f92dc6328708291e8638eb3d9c5940e58

# ghcr.io/astral-sh/uv:0.9.30
COPY --from=ghcr.io/astral-sh/uv@sha256:538e0b39736e7feae937a65983e49d2ab75e1559d35041f9878b7b7e51de91e4 /uv /uvx /usr/local/bin/

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=0 \
    UV_PYTHON_INSTALL_DIR=/opt/uv-python \
    UV_PYTHON_DOWNLOADS=automatic \
    MEMLIFE_RIVALS=/rivals \
    MEM0_TELEMETRY=False \
    GRAPHITI_TELEMETRY_ENABLED=false \
    HF_HOME=/cache/hf \
    PATH=/app/.venv/bin:$PATH \
    PYTHONPATH=/app

WORKDIR /app
# keepfold from the source tree; `ee/` stays only because the uv workspace lock lists it
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
COPY skills ./skills
COPY docs/GUIDE.md ./docs/GUIDE.md
COPY ee ./ee
COPY scripts ./scripts
COPY memlife ./memlife
RUN uv sync --locked --no-dev --package keepfold

# `memlife` runs from /app/memlife: the Keepfold adapter loads scripts/ from this checkout
RUN printf '#!/bin/sh\nexec python -m memlife "$@"\n' > /usr/local/bin/memlife \
    && chmod 755 /usr/local/bin/memlife

# Rivals, only when asked: --build-arg RIVALS="mempalace basic-memory mem0 graphiti".
# Pins and flags are the install lines of memlife/adapters/rivals/SUPPLY.md.
ARG RIVALS=""
RUN set -e; \
    for r in $RIVALS; do \
      case "$r" in \
        mempalace) \
          uv venv --python 3.12 /rivals/mempalace; \
          uv pip install --python /rivals/mempalace/bin/python --only-binary :all: "mempalace==3.12.0" ;; \
        basic-memory) \
          uv venv --python 3.12 /rivals/basic-memory; \
          uv pip install --python /rivals/basic-memory/bin/python "basic-memory==1.0.0" ;; \
        mem0) \
          uv venv --python 3.12 /rivals/mem0; \
          uv pip install --python /rivals/mem0/bin/python --only-binary :all: --exclude-newer 2026-11-20T00:00:00Z "mem0ai==2.2.1" "fastembed==0.9.1" ;; \
        graphiti) \
          uv venv --python 3.12 /rivals/graphiti; \
          uv pip install --python /rivals/graphiti/bin/python --only-binary :all: --exclude-newer 2026-11-20T00:00:00Z "graphiti-core[kuzu]==0.31.2" "fastembed==0.9.1" ;; \
        *) echo "unknown rival: $r" >&2; exit 1 ;; \
      esac; \
    done

RUN useradd --create-home --uid 10001 memlife \
    && mkdir -p /out /cache/hf /rivals /home/memlife/.keepfold /opt/uv-python \
    && chown -R memlife /out /cache /rivals /home/memlife /opt/uv-python
USER memlife
WORKDIR /out
ENTRYPOINT ["memlife"]
CMD ["verify"]

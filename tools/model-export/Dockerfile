FROM python:3.11.11-slim-bookworm@sha256:081075da77b2b55c23c088251026fb69a7b2bf92471e491ff5fd75c192fd38e5

ARG UV_VERSION=0.11.18

ENV DEBIAN_FRONTEND=noninteractive \
    HF_HUB_OFFLINE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONHASHSEED=0 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TRANSFORMERS_OFFLINE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/model-export/.venv

RUN python -m pip install --no-cache-dir "uv==${UV_VERSION}"

WORKDIR /opt/model-export
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY . ./
ENV PATH="/opt/model-export/.venv/bin:${PATH}"

ENTRYPOINT ["python"]
CMD ["export_birefnet.py", "--help"]

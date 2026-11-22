ARG PYTHON_IMAGE=python:3.14.4-slim-bookworm@sha256:fc74d22ffd0d5ac395a4b7bdda75a4539758862c49ebf3005647084631e63789
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.9@sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d
FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS toolchain
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /opt/project

FROM toolchain AS build
COPY pyproject.toml uv.lock README.md ./
COPY src/ ./src/
RUN uv sync --locked --no-dev --no-editable \
    && /opt/venv/bin/telegram-data --version

FROM ${PYTHON_IMAGE} AS runtime
ENV PATH="/opt/venv/bin:${PATH}" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN groupadd --gid 1000 app && useradd --uid 1000 --gid 1000 --create-home app
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
USER app
ENTRYPOINT ["telegram-data"]
CMD ["doctor"]

FROM runtime AS tests
COPY --chown=app:app scripts/ ./scripts/
COPY --chown=app:app taxonomy/ ./taxonomy/
COPY --chown=app:app tests/ ./tests/
ENTRYPOINT ["python", "-m", "unittest"]
CMD ["discover", "-s", "tests/unit", "-p", "test_*.py", "-v"]

FROM build AS notebook-build
RUN uv sync --locked --no-dev --no-editable --extra notebook \
    && /opt/venv/bin/jupyter lab --version

FROM runtime AS notebook
COPY --from=notebook-build /opt/venv /opt/venv
COPY docker/jupyter/jupyter_server_config.py /etc/jupyter/jupyter_server_config.py
COPY --chown=app:app notebooks/ /workspace/notebooks/
ENV JUPYTER_RUNTIME_DIR=/tmp/jupyter-runtime
WORKDIR /workspace/notebooks
ENTRYPOINT ["jupyter", "lab"]
CMD ["--config=/etc/jupyter/jupyter_server_config.py"]

FROM runtime AS app

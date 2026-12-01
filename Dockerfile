FROM rust:1-bookworm AS rust
FROM python:3.12-bookworm AS build
COPY --from=rust /usr/local/rustup /usr/local/rustup
COPY --from=rust /usr/local/cargo/bin /usr/local/cargo/bin
ENV RUSTUP_HOME=/usr/local/rustup PATH=/usr/local/cargo/bin:$PATH
WORKDIR /build
RUN --mount=type=secret,id=build_ca \
    if [ -s /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca CARGO_HTTP_CAINFO=/run/secrets/build_ca; fi && \
    pip install --no-cache-dir 'maturin>=1.8,<2'
COPY crates/ragcore crates/ragcore
RUN --mount=type=secret,id=build_ca \
    if [ -s /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca CARGO_HTTP_CAINFO=/run/secrets/build_ca; fi && \
    maturin build --release --locked -i python3 --manifest-path crates/ragcore/Cargo.toml --features extension-module --out /wheels

FROM python:3.12-slim-bookworm AS python-wheels
WORKDIR /build
COPY pyproject.toml ./
COPY src src
ARG RAGFORGE_EXTRAS=""
RUN --mount=type=secret,id=build_ca \
    if [ -s /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca CARGO_HTTP_CAINFO=/run/secrets/build_ca; fi && \
    pip wheel --wheel-dir /wheels ".${RAGFORGE_EXTRAS}"

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY --from=build /wheels /wheels
COPY --from=python-wheels /wheels /wheels
ARG RAGFORGE_EXTRAS=""
RUN pip install --no-cache-dir --no-index --find-links=/wheels ragcore "ragforge${RAGFORGE_EXTRAS}" && rm -rf /wheels \
    && useradd --create-home --uid 10001 ragforge && mkdir -p /data/documents && chown ragforge:ragforge /data/documents
COPY --chown=ragforge:ragforge alembic.ini ./
COPY --chown=ragforge:ragforge evals evals
USER ragforge
CMD ["uvicorn", "ragforge.api.app:app", "--host", "0.0.0.0", "--port", "8000"]

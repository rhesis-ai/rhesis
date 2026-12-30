# syntax=docker/dockerfile:1
# The runner's image: Python, Wasmtime, and a second Python compiled to WebAssembly that runs the
# user's code. No backend code, no database drivers.

# Python 3.14 for both, so this Python can precompile the guest's standard library.
FROM mirror.gcr.io/library/python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS python

# Wasmtime's patch releases, which its PyPI package doesn't get. Same major as in pyproject.toml.
FROM scratch AS wasmtime-amd64
ADD --checksum=sha256:90dc896b79480ac4725cad43cb2a3b9173eaf7501e3bdae919dc1c285723455c \
    https://github.com/bytecodealliance/wasmtime/releases/download/v48.0.12/wasmtime-v48.0.12-x86_64-linux-c-api.tar.xz /wasmtime.tar.xz
FROM scratch AS wasmtime-arm64
ADD --checksum=sha256:2c2407ed739838156898a7b07f66ff79785a50ecf05340e942b3ea5f29057423 \
    https://github.com/bytecodealliance/wasmtime/releases/download/v48.0.12/wasmtime-v48.0.12-aarch64-linux-c-api.tar.xz /wasmtime.tar.xz
FROM wasmtime-${TARGETARCH} AS wasmtime

FROM python AS build
COPY --from=mirror.gcr.io/astral/uv:0.11.19 /uv /bin/
ENV UV_LINK_MODE=copy UV_NO_MANAGED_PYTHON=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --compile-bytecode

COPY --from=wasmtime /wasmtime.tar.xz /build/
COPY image/ /build/
RUN /app/.venv/bin/python /build/swap_wasmtime.py /build/wasmtime.tar.xz

ADD --checksum=sha256:b14b2a33a64ab8b48cc21ab0fcc87d6164de8b60edb174d75a031ccea5112a81 \
    https://github.com/brettcannon/cpython-wasi-build/releases/download/v3.14.11/python-3.14.11-wasi_sdk-24.zip /build/python.zip
RUN uv export --locked --only-group guest --no-emit-project -o /build/guest.txt -q && \
    uv pip install --require-hashes --only-binary :all: --target /guest/packages -r /build/guest.txt
COPY guest/code_runtime /guest/packages/code_runtime
COPY src /app/src
RUN PYTHONPATH=/app/src /app/.venv/bin/python /build/build_guest.py /build/python.zip

FROM python
# Not readable, so the kernel closes a Python process's memory to others from its first moment.
RUN chmod 711 /usr/local/bin/python3.14
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin runner && \
    install -d -o runner -g runner /run/code-runner
COPY --from=build /app/.venv /app/.venv
COPY --from=build /guest /guest
COPY src /app/src
ENV PATH="/app/.venv/bin:$PATH" PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-m", "rhesis.code_runner.healthcheck"]
CMD ["python", "-m", "rhesis.code_runner.server"]

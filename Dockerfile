FROM ghcr.io/astral-sh/uv:0.11.7-python3.13-trixie-slim

ENV UV_PYTHON_DOWNLOADS=never \
    UV_NO_CACHE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project
COPY hunter.py ./

# hunter.py keeps its lock and order marker in the working directory.
# Mount persistent storage here: losing the marker weakens the duplicate-order guard.
RUN mkdir /data && chown 1000:1000 /data
WORKDIR /data
USER 1000:1000

# Read-only by default; pass --provision to enable billable creation.
ENTRYPOINT ["uv", "run", "--project", "/app", "--no-sync", "/app/hunter.py"]

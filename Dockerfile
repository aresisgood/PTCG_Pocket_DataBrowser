FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /uvx /usr/local/bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    HOME=/home/app \
    STREAMLIT_SERVER_PORT=7860 \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    PTCG_RELEASE_REPO=aresisgood/PTCG_Pocket_DataBrowser \
    PTCG_RELEASE_TAG=latest \
    PTCG_RELEASE_CACHE_DIR=/app/data/release_cache

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project

COPY project_config.py ./
COPY analysis ./analysis
COPY app ./app
COPY scraper ./scraper
COPY orchestration ./orchestration
COPY dbt ./dbt

RUN uv sync --locked --no-dev

ENV PATH="/app/.venv/bin:$PATH"

RUN groupadd --gid 1000 app \
    && useradd --uid 1000 --gid 1000 --create-home --shell /bin/sh app \
    && mkdir -p /app/data/release_cache /home/app \
    && chown -R app:app /app/data /home/app

USER app

EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; resp = urllib.request.urlopen('http://127.0.0.1:7860/_stcore/health', timeout=3); assert resp.read().strip() == b'ok'"

CMD ["streamlit", "run", "app/main.py", "--server.address=0.0.0.0", "--server.port=7860", "--server.headless=true", "--browser.gatherUsageStats=false"]

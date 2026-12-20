FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CAR_TRACKER_DB_PATH=/app/data/cars.db

WORKDIR /app

# Create dedicated non-root user and group
RUN groupadd --gid 10001 appgroup \
    && useradd --uid 10001 --gid appgroup --create-home --shell /usr/sbin/nologin appuser

# Copy packaging metadata and application source
COPY pyproject.toml README.md ./
COPY src/ ./src/
COPY app.py ./
COPY tests/sample_data/ ./tests/sample_data/

# Install runtime dependencies and package
RUN pip install --no-cache-dir . \
    && mkdir -p /app/data /app/logs \
    && chown -R appuser:appgroup /app

USER appuser

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3)" || exit 1

CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true"]

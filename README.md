# Car Price Tracker

A local-first, containerized Python data pipeline and analytics dashboard for monitoring used-car listings, detecting real price drops over time, and surfacing genuinely undervalued deals below the market median.

Built without cloud lock-in (SQLite + Docker Compose + Streamlit + GitHub Actions CI) as a clean, reproducible DevOps / Data Engineering portfolio project.

---

## Problem Solved

Used-car marketplaces are noisy and hard to track manually:
- Listing fields come in inconsistent formats (`"14.500 €"`, `"14 500 EUR"`, `"112k km"`, `"Diesel / Motorină"`, `"Automată / DSG"`).
- Sellers drop prices quietly or relist vehicles without transparent history.
- "Cheap" listings are often misleading due to extreme mileage (ex-fleet/taxi vehicles) or suspected odometer typos/rollbacks.

**Car Price Tracker** automates periodic ingestion, normalizes messy listing strings, stores a deduplicated price time-series in SQLite, benchmarks each car against comparable peers (`brand + model + year ±1`), flags mileage anomalies, and presents actionable insights in a web dashboard and terminal/file reports.

---

## Architecture & Data Flow

```mermaid
flowchart LR
    S["Data Sources (JSON / HTML Collectors)"] --> C["Collector Layer (Timeout, Retry/Backoff, Rate Limit, robots.txt)"]
    C --> N["Normalizer (Price, KM, Year, Fuel, Brand/Model)"]
    N --> DB[("SQLite Volume (cars.db: listings + price_history)")]
    DB --> A["Analyzer (Market Medians, Price Drops, KM Anomalies)"]
    A --> R["Structured Logs & Reports (logs/)"]
    DB --> UI["Streamlit Dashboard (Port 8501)"]
    A --> UI
```

---

## Quick Start (One Command)

Run both services (`tracker` on a 6-hour schedule + `dashboard` on port `8501`) with persistent SQLite storage:

```bash
docker compose up --build
```

Then open the dashboard in your browser: **http://localhost:8501**

- Data persists across container restarts in the `car_tracker_data` named volume (`/app/data/cars.db`).
- Reports are persisted in the `car_tracker_logs` named volume (`/app/logs`).
- Override the polling interval if needed: `TRACKER_INTERVAL_SECONDS=3600 docker compose up --build`.
- Stop cleanly (graceful `SIGTERM` shutdown): `docker compose down`.

### Local Development (Without Docker)

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\pytest.exe
.\.venv\Scripts\ruff.exe check .

# Run offline demo pipeline (loads two sequential snapshots into cars.db):
.\.venv\Scripts\python.exe -m src.main --run-all-snapshots --exclude-km-anomalies --save-report

# Launch Streamlit dashboard:
.\.venv\Scripts\streamlit.exe run app.py
```

---

## Project Structure

```text
car-price-tracker/
├── .github/workflows/ci.yml   # GitHub Actions: Ruff lint -> Pytest -> Docker build & smoke test
├── src/
│   ├── collector.py           # BaseCollector, MockCollector (offline JSON), HtmlCollector (requests + BS4)
│   ├── normalizer.py          # Dirty-string cleaners + peer grouping & KM-adjusted median pricing
│   ├── database.py            # SQLite persistence (listings + deduplicated price_history)
│   ├── analyzer.py            # Price drops, best deals below market median, KM anomaly detection
│   └── main.py                # Structured logging, CLI pipeline, periodic loop with graceful shutdown
├── app.py                     # Interactive Streamlit dashboard (filters, KPIs, sortable table, Altair charts)
├── tests/
│   ├── sample_data/cars_sample.json  # 15 realistic listings across 2 runs (drops, format variance, KM outliers)
│   └── test_*.py              # Unit, integration, and headless Streamlit AppTest suite
├── Dockerfile                 # python:3.12-slim, non-root user, built-in healthcheck
├── docker-compose.yml         # Multi-service stack (dashboard + periodic tracker + shared volumes)
└── pyproject.toml             # Packaging, Ruff rules, and Pytest configuration
```

---

## Design Decisions

- **Deduplication at Write Time (`price_history`)**: Every listing is uniquely keyed by `id_extern`. On subsequent runs, `listings.ultima_verificare` is updated while preserving `data_prima_aparitie`, and a new row is appended to `price_history` **only when the normalized price or currency actually changes**. Re-ingesting `"15.200 €"` as `"15 200 EUR"` creates zero duplicate time-series rows.
- **Time-Series Schema (`listings` + `price_history`)**: Separating current vehicle attributes (`listings`) from immutable price snapshots (`price_history`) keeps queries fast, enables accurate tracking of both latest and cumulative price drops, and powers per-listing price evolution charts in the dashboard.
- **Comparable Market Median (`brand + model + year ±1`)**: Averages are easily skewed by luxury trims or extreme outliers. Grouping comparable vehicles by canonicalized `brand`, `model`, and `year ±1` and computing the **median** produces a resilient benchmark. A mileage-adjusted reference price and leave-one-out peer KM anomaly detection (`detect_km_anomalies`) prevent high-mileage fleet cars or odometer typos from masquerading as top deals.
- **Resilient & Polite HTTP Collection**: `HtmlCollector` enforces explicit request timeouts, retries transient network errors and `429`/`5xx` responses with **exponential backoff** (honoring `Retry-After` headers while failing fast on permanent `4xx` errors), sends an identifiable `User-Agent`, applies a configurable rate-limit delay between requests, and checks `robots.txt` per host.
- **Production-Style Observability & Container Hygiene**: Operational events use structured logging (key-value text or JSONL) instead of bare `print()` calls. The Docker image runs on `python:3.12-slim` under a dedicated non-root user (`UID 10001`), includes container healthchecks, and handles `SIGTERM`/`SIGINT` cleanly for zero-hang container restarts.

---

## CI/CD Pipeline

Every push and Pull Request targeting `main` automatically runs [`.github/workflows/ci.yml`](.github/workflows/ci.yml):
1. **Linting** with `ruff check .`
2. **Automated Testing** with `pytest` (unit, database, collector retry/backoff/robots, pipeline CLI, and headless Streamlit `AppTest`)
3. **Container Verification** via `docker build` followed by a non-root runtime import smoke test

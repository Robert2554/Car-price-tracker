# Car Price Tracker

A local-first, containerized Python data pipeline and interactive analytics dashboard that tracks used-car listings over time, detects genuine price drops, and highlights deals priced below the market median.

Built as a self-contained DevOps and Data Engineering portfolio project using **Python 3.12**, **SQLite**, **Streamlit**, **Altair**, **Docker Compose**, and **GitHub Actions CI** — with zero cloud vendor lock-in.

---

## Problem Solved

Tracking used-car markets manually is tedious and error-prone:
- Listings mix inconsistent text formats (`"14.500 €"`, `"14 500 EUR"`, `"112k km"`, `"Diesel / Motorină"`, `"Automată / DSG"`).
- Sellers reduce prices quietly without exposing historical pricing.
- Low asking prices can be deceptive when caused by extreme mileage (ex-fleet/taxi vehicles) or suspected odometer rollbacks/typos.

**Car Price Tracker** automates periodic collection, normalizes noisy fields into canonical values, maintains a deduplicated price time-series in SQLite, benchmarks each vehicle against comparable peers (`brand + model + year ±1`), flags mileage anomalies, and presents actionable reports in both the terminal and a web dashboard.

---

## Screenshots

### Main Dashboard View (Filters, KPIs & Sortable Listings Table)

![Main Dashboard View](docs/dashboardupdated.png)

### Listing Detail View (Price History & Comparable `km vs. price` Scatter Plot)

![Price Evolution and Comparable Scatter Plot](docs/chartsupdated.png)

---

## Architecture & Data Flow

```mermaid
flowchart LR
    S["Sources (JSON / HTML Collectors)"] --> C["Collector (Timeout, Retry/Backoff, Rate Limit, robots.txt)"]
    C --> N["Normalizer (Price, KM, Year, Fuel, Gearbox, Brand/Model)"]
    N --> DB[("SQLite (cars.db: listings + price_history)")]
    DB --> A["Analyzer (Market Medians, Price Drops, KM Anomalies)"]
    A --> LOG["Structured Logs & Reports (logs/)"]
    DB --> UI["Streamlit Dashboard (Port 8501)"]
    A --> UI
```

---

## How It Works

Each listing moves through normalization, deduplicated storage, and peer-group benchmarking before surfacing in reports or the dashboard.

### Concrete Transformation Example

**1. Raw listing input (dirty strings from a marketplace):**

```json
{
  "id_extern": "av-golf-01",
  "sursa": "autovit",
  "titlu": "VW Golf 7.5 2.0 TDI Highline DSG",
  "marca": "VW",
  "model": "Golf 7.5",
  "an_fabricatie": "2019",
  "km": "145 000 km",
  "combustibil": "Diesel / Motorină",
  "cutie_viteze": "Automată / DSG",
  "oras": "București",
  "pret": "14.500 €"
}
```

**2. Normalized output (`src/normalizer.py`):**

```json
{
  "id_extern": "av-golf-01",
  "sursa": "autovit",
  "marca": "Volkswagen",
  "model": "Golf",
  "an_fabricatie": 2019,
  "km": 145000,
  "combustibil": "Diesel",
  "cutie_viteze": "Automată",
  "pret": 14500.0,
  "moneda": "EUR"
}
```

**3. Market median benchmark (`Volkswagen Golf`, production year `2019 ±1` → `2018–2020`):**

| Metric | Value | Meaning |
| --- | --- | --- |
| Comparable peer group | `5` active listings (`2018–2020`) | Same canonical brand & model within ±1 year |
| Peer market median price | `15,200 EUR` | Robust benchmark unaffected by extreme outliers |
| Peer median mileage | `145,000 km` | Reference mileage for the same group |
| Listing price vs. median | **`-4.61%`** (`-700 EUR`) | Priced below market median |
| KM signal | `km_normali` | Mileage aligns with peers (no fleet/rollback warning) |

If a subsequent run sees the same `id_extern` drop to `"13.400 €"`, `price_history` records the new price point (`-1,100 EUR` / `-7.59%`), recalculates its median gap (`-11.84%`), and flags it in both the **Price Drops** and **Top Deals** sections.

---

## Sample Terminal Output (`python -m src.main`)

Running the offline two-snapshot demo emits structured operational logs (`stderr`) followed by a clean summary report (`stdout`, optionally saved to `logs/`):

```text
2026-12-20T17:49:22+00:00 | INFO | __main__ | Salvare în SQLite finalizată | db_path="cars.db" processed=15 new_listings=0 price_changes=5
2026-12-20T17:49:23+00:00 | INFO | __main__ | Recalculare mediane pe grupuri marcă/model/an finalizată | year_tolerance=1 medians_calculated=15
2026-12-20T17:49:23+00:00 | INFO | __main__ | Analiză finalizată | price_drops=4 best_deals=5 km_anomalies=2
==============================================================================
CAR-PRICE-TRACKER | RAPORT ANALIZĂ PIAȚĂ AUTO SH
==============================================================================
Sumar rulare    : colectate=15 | noi=0 | modificări_preț=5 | mediane_calculate=15

1. SCĂDERI REALE DE PREȚ (4)
------------------------------------------------------------------------------
  1. Skoda Octavia 3 FL 2.0 TDI Style DSG (2020, 132,000 km, București)
     Preț: 16,500 EUR -> 14,400 EUR | Scădere: -2,100 EUR (-12.73%) | Sursă: autovit
  2. BMW Seria 3 320d G20 Steptronic (2019, 142,000 km, București)
     Preț: 23,800 EUR -> 21,200 EUR | Scădere: -2,600 EUR (-10.92%) | Sursă: autovit
  3. VW Golf 7.5 2.0 TDI Highline DSG (2019, 145,000 km, București)
     Preț: 14,900 EUR -> 13,400 EUR | Scădere: -1,500 EUR (-10.07%) | Sursă: autovit

2. TOP OFERTE SUB MEDIANA PIEȚEI (5)
------------------------------------------------------------------------------
  1. BMW Seria 3 320d G20 Steptronic (2019, 142,000 km, București)
     Preț: 21,200 EUR vs mediană 24,900 EUR (-14.86%, economie 3,700 EUR) | Ajustat km: -14.14% [km_normali]

3. ANOMALII DE KILOMETRAJ DE VERIFICAT / FILTRAT (2)
------------------------------------------------------------------------------
  1. [km_neobisnuit_de_mari] Skoda Octavia 1.6 TDI rulaj mare ex-flotă (2020) - 395,000 km
  2. [km_neobisnuit_de_mici] VW Golf 7.5 1.6 TDI km foarte puțini (2019) - 18,000 km
==============================================================================
```

---

## Quick Start

### Option 1: Docker Compose (Recommended — One Command)

Starts both services (`tracker` running every 6 hours + `dashboard` on port `8501`) with persistent named volumes for `cars.db` and `logs/`:

```bash
docker compose up --build
```

Open the dashboard at **http://localhost:8501**.

- Override the polling interval: `TRACKER_INTERVAL_SECONDS=3600 docker compose up --build`
- Stop cleanly (graceful `SIGTERM` shutdown): `docker compose down`

### Option 2: Local Python Setup (`.venv` + `pyproject.toml`)

All dependencies are declared in `pyproject.toml` (no `requirements.txt`).

**Windows (PowerShell):**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

# Run linter and full test suite (78 tests, including headless Streamlit AppTest)
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\pytest.exe

# Populate cars.db with the two sample snapshots and save a report in logs/
.\.venv\Scripts\python.exe -X utf8 -m src.main --run-all-snapshots --exclude-km-anomalies --save-report

# Launch the Streamlit dashboard locally
.\.venv\Scripts\streamlit.exe run app.py
```

**Linux / macOS:**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"

# Run linter and full test suite
.venv/bin/ruff check .
.venv/bin/pytest

# Populate cars.db with the two sample snapshots and save a report in logs/
.venv/bin/python -m src.main --run-all-snapshots --exclude-km-anomalies --save-report

# Launch the Streamlit dashboard locally
.venv/bin/streamlit run app.py
```

---

## Project Structure

```text
car-price-tracker/
├── .github/workflows/ci.yml           # CI pipeline: Ruff lint -> Pytest -> Docker build & non-root check
├── docs/
│   ├── dashboardupdated.png           # Dashboard overview screenshot
│   └── chartsupdated.png              # Price history & km-vs-price scatter screenshot
├── src/
│   ├── collector.py                   # BaseCollector, MockCollector (offline JSON), HtmlCollector (requests + BS4)
│   ├── normalizer.py                  # String cleaning, peer grouping, and KM-adjusted median pricing
│   ├── database.py                    # SQLite persistence (listings + deduplicated price_history)
│   ├── analyzer.py                    # Price drops, top below-median deals, KM anomaly detection
│   └── main.py                        # Structured logging, CLI pipeline, periodic loop with signal handling
├── app.py                             # Interactive Streamlit dashboard connected to cars.db
├── tests/
│   ├── sample_data/cars_sample.json   # 15 realistic listings across 2 runs (drops, format variance, KM outliers)
│   └── test_*.py                      # Unit, integration, and headless Streamlit AppTest suite
├── Dockerfile                         # python:3.12-slim, non-root user (UID 10001), built-in healthcheck
├── docker-compose.yml                 # Multi-service stack (dashboard + periodic tracker + shared volumes)
└── pyproject.toml                     # Dependencies, setuptools package discovery, Ruff & Pytest config
```

---

## Design Decisions

- **Write-Time Deduplication in `price_history`**: Each vehicle is keyed by a unique `id_extern`. On subsequent runs, `listings.ultima_verificare` is updated while preserving `data_prima_aparitie`, and a new row is inserted into `price_history` **only when the normalized price or currency changes**. Re-ingesting `"15.200 €"` as `"15 200 EUR"` creates zero duplicate rows, keeping historical charts and price-drop queries exact.
- **Time-Series Schema (`listings` + `price_history`)**: Separating current listing metadata (`listings`) from append-only price snapshots (`price_history`) keeps dashboard filters fast while preserving full price history per vehicle.
- **Comparable Market Median (`brand + model + year ±1`)**: Means are easily distorted by high-trim variants or extreme outliers. Grouping comparable cars by canonicalized `brand`, `model`, and `year ±1` and taking the **median** produces a reliable market benchmark. Combining this with a mileage-adjusted score and leave-one-out peer KM anomaly detection (`detect_km_anomalies`) prevents 395,000 km fleet cars or 18,000 km typo listings from skewing deal rankings.
- **Resilient & Polite HTTP Collection**: `HtmlCollector` enforces explicit timeouts, retries transient network errors and `429`/`5xx` responses with **exponential backoff** (respecting `Retry-After` headers while failing fast on permanent `4xx` errors), sends an explicit `User-Agent`, applies a configurable rate-limit pause between requests, and checks `robots.txt` per host.
- **Container & CI Hygiene**: Operational logs are structured (`text` key-value or `json` lines) with zero bare `print()` calls. The Docker image runs under a non-root user on `python:3.12-slim` with container healthchecks, and GitHub Actions automatically validates `ruff check .`, `pytest`, and `docker build` on every push and pull request to `main`.

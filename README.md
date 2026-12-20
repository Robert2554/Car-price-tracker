# car-price-tracker

Proiect Python local (fără cloud/AWS) pentru urmărirea anunțurilor de mașini second-hand, detectarea scăderilor reale de preț și identificarea ofertelor sub mediana pieței.

## Structura proiectului

```text
car-price-tracker/
├── src/
│   ├── __init__.py
│   ├── collector.py     # `BaseCollector`, `MockCollector` (JSON offline), `HtmlCollector` (requests + BeautifulSoup)
│   ├── database.py      # SQLite (`cars.db`): tabelele `listings` și `price_history` cu deduplicare
│   ├── normalizer.py    # Curățare stringuri (preț, km, an, combustibil, cutie) și calcul mediană ±1 an
│   ├── analyzer.py      # Scăderi de preț, top oferte sub mediană, anomalii de kilometraj
│   └── main.py          # Pipeline complet, logging structurat și raport terminal / `logs/`
├── app.py               # Dashboard web local Streamlit conectat la `cars.db`
├── tests/
│   ├── sample_data/
│   │   └── cars_sample.json  # 15 anunțuri fictive realiste (2 rulări succesive)
│   ├── test_collector.py
│   ├── test_database.py
│   ├── test_normalizer.py
│   ├── test_analyzer.py
│   ├── test_main.py
│   └── test_app.py
└── pyproject.toml
```

## Instalare & rulare teste

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\pytest.exe
```

## Rulare dashboard web local (Streamlit)

```powershell
.\.venv\Scripts\streamlit.exe run app.py
```

## Rulare pipeline offline (demo complet)

```powershell
.\.venv\Scripts\python.exe -m src.main --run-all-snapshots --exclude-km-anomalies --save-report
```

Opțiuni utile:
- `--log-format json --log-file logs/tracker.jsonl` — loguri structurate în format JSON Lines;
- `--save-report --logs-dir logs` — salvează raportul final într-un fișier timestamped din `logs/`;
- `--source html --url https://...` — rulează `HtmlCollector` pe paginile configurate.

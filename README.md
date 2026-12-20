# car-price-tracker

Proiect Python local (fără cloud/AWS) pentru urmărirea anunțurilor de mașini second-hand, detectarea scăderilor reale de preț și identificarea ofertelor sub mediana pieței.

## Structura proiectului

```text
car-price-tracker/
├── src/
│   ├── __init__.py
│   ├── database.py      # SQLite (`cars.db`): tabelele `listings` și `price_history` cu deduplicare
│   ├── normalizer.py    # Curățare stringuri (preț, km, an, combustibil, cutie) și calcul mediană ±1 an
│   └── analyzer.py      # Scăderi de preț, top oferte sub mediană, anomalii de kilometraj
├── tests/
│   ├── sample_data/
│   │   └── cars_sample.json  # 15 anunțuri fictive realiste (2 rulări succesive)
│   ├── test_database.py
│   ├── test_normalizer.py
│   └── test_analyzer.py
└── pyproject.toml
```

## Rulare teste

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\pytest
```

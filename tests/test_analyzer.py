"""Teste unitare și de integrare pe setul realist de 15 anunțuri (`cars_sample.json`)."""

import json
from pathlib import Path

import pytest

from src.analyzer import (
    detect_km_anomalies,
    get_best_deals,
    get_price_drops,
    refresh_market_medians,
)
from src.database import Database
from src.normalizer import normalize_listing

SAMPLE_DATA_PATH = Path(__file__).parent / "sample_data" / "cars_sample.json"


@pytest.fixture
def populated_db(tmp_path) -> Database:
    """Încarcă ambele rulări din `cars_sample.json` într-un `cars.db` temporar."""
    payload = json.loads(SAMPLE_DATA_PATH.read_text(encoding="utf-8"))
    db = Database(tmp_path / "cars.db")

    run1 = payload["rulare_anterioara"]
    run2 = payload["rulare_curenta"]

    assert len(run1["anunturi"]) == 15
    assert len(run2["anunturi"]) == 15

    db.upsert_many(
        (normalize_listing(item) for item in run1["anunturi"]),
        timestamp=run1["timestamp"],
    )
    db.upsert_many(
        (normalize_listing(item) for item in run2["anunturi"]),
        timestamp=run2["timestamp"],
    )
    refresh_market_medians(db)

    yield db
    db.close()


def test_sample_data_deduplication_and_history_counts(populated_db: Database):
    listings = populated_db.get_all_listings()
    assert len(listings) == 15

    # 15 înregistrări inițiale + 4 scăderi de preț + 1 creștere de preț = 20 rânduri în price_history.
    # Cele 10 anunțuri cu preț nemodificat (inclusiv cele cu alt format text) NU trebuie duplicate.
    total_history_rows = populated_db.connection.execute(
        "SELECT COUNT(*) AS cnt FROM price_history"
    ).fetchone()["cnt"]
    assert total_history_rows == 20

    # Verificăm explicit av-golf-02: "15.200 €" -> "15 200 EUR" = același preț => 1 singur rând
    golf_02 = populated_db.get_listing_by_external_id("av-golf-02")
    assert golf_02 is not None
    assert len(populated_db.get_price_history(golf_02["id"])) == 1

    # Verificăm av-golf-01: "14.900 €" -> "13.400 €" => 2 rânduri
    golf_01 = populated_db.get_listing_by_external_id("av-golf-01")
    assert golf_01 is not None
    history_01 = populated_db.get_price_history(golf_01["id"])
    assert [row["pret"] for row in history_01] == [14900.0, 13400.0]


def test_get_price_drops_detects_real_drops_only(populated_db: Database):
    drops = get_price_drops(populated_db)
    dropped_ids = [item["id_extern"] for item in drops]

    # Exact cele 4 anunțuri cu scădere de preț (ordonate descrescător după scadere_pct)
    assert dropped_ids == ["av-oct-01", "av-bmw-01", "av-golf-01", "av-bmw-03"]
    # av-golf-04 a crescut de la 14.800 la 15.100 => nu trebuie să apară la scăderi
    assert "av-golf-04" not in dropped_ids

    by_id = {item["id_extern"]: item for item in drops}

    # Skoda Octavia av-oct-01: 16.500 -> 14.400 (-2.100 EUR / -12.73%)
    assert by_id["av-oct-01"]["scadere_eur"] == 2100.0
    assert by_id["av-oct-01"]["scadere_pct"] == pytest.approx(12.73, abs=0.01)
    assert by_id["av-oct-01"]["diferenta_eur"] == -2100.0

    # BMW Seria 3 av-bmw-01: 23.800 -> 21.200 (-2.600 EUR / -10.92%)
    assert by_id["av-bmw-01"]["scadere_eur"] == 2600.0
    assert by_id["av-bmw-01"]["scadere_pct"] == pytest.approx(10.92, abs=0.01)

    # VW Golf av-golf-01: 14.900 -> 13.400 (-1.500 EUR / -10.07%)
    assert by_id["av-golf-01"]["scadere_eur"] == 1500.0
    assert by_id["av-golf-01"]["scadere_pct"] == pytest.approx(10.07, abs=0.01)


def test_detect_km_anomalies_finds_low_and_high_outliers(populated_db: Database):
    anomalies = detect_km_anomalies(populated_db)
    anomalies_by_id = {item["id_extern"]: item for item in anomalies}

    # Exact 2 anomalii în setul de date: Golf cu 18.000 km și Octavia cu 395.000 km
    assert set(anomalies_by_id.keys()) == {"olx-golf-05", "olx-oct-05"}
    assert anomalies_by_id["olx-golf-05"]["tip_anomalie"] == "km_neobisnuit_de_mici"
    assert anomalies_by_id["olx-oct-05"]["tip_anomalie"] == "km_neobisnuit_de_mari"
    assert anomalies_by_id["olx-oct-05"]["raport_fata_de_medie"] > 2.0
    assert anomalies_by_id["olx-golf-05"]["raport_fata_de_medie"] < 0.2


def test_get_best_deals_below_median_and_anomaly_filtering(populated_db: Database):
    # Fără filtrarea anomaliilor, olx-oct-05 (11.900 €) pare cea mai ieftină Octavia,
    # dar are semnalul `km_mult_peste_mediana`.
    raw_deals = get_best_deals(populated_db, top_n=10, exclude_km_anomalies=False)
    raw_by_id = {d["id_extern"]: d for d in raw_deals}
    assert "olx-oct-05" in raw_by_id
    assert raw_by_id["olx-oct-05"]["semnal_km"] == "km_mult_peste_mediana"
    assert (
        raw_by_id["olx-oct-05"]["diferenta_ajustata_km_pct"]
        > raw_by_id["olx-oct-05"]["diferenta_fata_de_mediana_pct"]
    )

    # Cu `exclude_km_anomalies=True`, cele mai bune oferte curate sunt cele 3 mașini cu scădere majoră
    clean_deals = get_best_deals(populated_db, top_n=5, max_diff_pct=-5.0, exclude_km_anomalies=True)
    clean_ids = [d["id_extern"] for d in clean_deals]
    assert "olx-oct-05" not in clean_ids
    assert set(clean_ids) == {"av-bmw-01", "av-golf-01", "av-oct-01"}

    # Verificăm că `refresh_market_medians` a salvat scorul în `price_history`
    latest_rows = {
        row["id_extern"]: row
        for row in populated_db.get_listings_with_latest_price(active_only=True)
    }
    assert latest_rows["av-golf-01"]["diferenta_fata_de_mediana_pct"] < -10.0
    assert latest_rows["av-bmw-01"]["diferenta_fata_de_mediana_pct"] < -10.0

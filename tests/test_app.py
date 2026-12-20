"""Teste unitare pentru logica de date, filtre, KPI-uri și grafice din `app.py`."""

from datetime import datetime, timezone
from pathlib import Path

import pytest

from app import (
    apply_filters,
    build_comparable_scatter_df,
    build_price_history_df,
    compute_kpis,
    create_km_price_scatter_chart,
    create_price_history_chart,
    load_dashboard_data,
)
from src.collector import MockCollector
from src.main import run_pipeline

SAMPLE_DATA_PATH = Path(__file__).parent / "sample_data" / "cars_sample.json"


@pytest.fixture
def dashboard_db(tmp_path) -> Path:
    db_path = tmp_path / "cars.db"
    for snap in ("rulare_anterioara", "rulare_curenta"):
        collector = MockCollector(SAMPLE_DATA_PATH, snapshot_key=snap, source_name=f"test_{snap}")
        run_pipeline(collector=collector, db_path=db_path, emit_report=False)
    return db_path


def test_load_dashboard_data_and_kpis(dashboard_db: Path):
    df, histories = load_dashboard_data(dashboard_db)
    assert len(df) == 15
    assert len(histories) == 15

    # Referință 2026-12-21 => cele 4 reduceri din 2026-12-20 sunt în ultimele 7 zile
    kpis_recent = compute_kpis(df, reference_time=datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc))
    assert kpis_recent["total_active"] == 15
    assert kpis_recent["recent_price_drops_7d"] == 4
    assert kpis_recent["median_price_eur"] == pytest.approx(16500.0)
    assert kpis_recent["avg_km"] > 100_000

    # Referință după 15 zile => 0 reduceri în ultimele 7 zile
    kpis_later = compute_kpis(df, reference_time=datetime(2027, 1, 5, 12, 0, tzinfo=timezone.utc))
    assert kpis_later["recent_price_drops_7d"] == 0


def test_apply_filters_combinations(dashboard_db: Path):
    df, _ = load_dashboard_data(dashboard_db)

    only_drops = apply_filters(df, only_price_drops=True)
    assert len(only_drops) == 4
    assert set(only_drops["id_extern"]) == {"av-oct-01", "av-bmw-01", "av-golf-01", "av-bmw-03"}

    vw_diesel_auto = apply_filters(
        df,
        marci=["Volkswagen"],
        combustibili=["Diesel"],
        cutii=["Automată"],
        pret_range=(12000.0, 15000.0),
    )
    assert list(vw_diesel_auto["id_extern"]) == ["av-golf-01"]

    no_anomalies = apply_filters(df, exclude_km_anomalies=True)
    assert len(no_anomalies) == 13
    assert "olx-golf-05" not in set(no_anomalies["id_extern"])
    assert "olx-oct-05" not in set(no_anomalies["id_extern"])


def test_detail_charts_data_and_altair_specs(dashboard_db: Path):
    df, histories = load_dashboard_data(dashboard_db)
    golf_row = df.loc[df["id_extern"] == "av-golf-01"].iloc[0]
    golf_id = int(golf_row["listing_id"])

    history_df = build_price_history_df(histories[golf_id])
    assert list(history_df["pret_eur"]) == [14900.0, 13400.0]
    hist_chart = create_price_history_chart(history_df)
    assert hist_chart.to_dict()["layer"]

    scatter_df, median_val = build_comparable_scatter_df(df, selected_listing_id=golf_id, year_tolerance=1)
    assert len(scatter_df) == 5
    assert (scatter_df["categorie"] == "Mașina selectată").sum() == 1
    assert (scatter_df["categorie"] == "Mașini similare").sum() == 4
    assert median_val == pytest.approx(15200.0)

    scatter_chart = create_km_price_scatter_chart(scatter_df, median_price_eur=median_val)
    assert len(scatter_chart.to_dict()["layer"]) == 3


def test_streamlit_apptest_renders_and_toggles_price_drops(dashboard_db: Path):
    from streamlit.testing.v1 import AppTest

    app_file = Path(__file__).resolve().parent.parent / "app.py"
    at = AppTest.from_file(str(app_file))
    at.run(timeout=15)
    assert not at.exception

    # Conectăm dashboard-ul la baza de date temporară de test
    at.sidebar.text_input[0].set_value(str(dashboard_db)).run(timeout=15)
    assert not at.exception

    # KPI-urile din partea de sus (4 metrici principale + 5 în detaliul ofertei)
    assert len(at.metric) >= 4
    assert at.metric[0].value == "15"
    assert at.metric[3].value == "4"

    # Activăm toggle-ul "Doar mașini cu scădere de preț"
    drop_toggle = next(t for t in at.sidebar.toggle if t.label == "Doar mașini cu scădere de preț")
    drop_toggle.set_value(True).run(timeout=15)
    assert not at.exception
    assert at.metric[0].value == "4"


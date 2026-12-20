"""Teste unitare și end-to-end pentru pipeline-ul și CLI-ul din `src.main`."""

import json
from pathlib import Path

from src.collector import MockCollector
from src.main import main, run_pipeline

SAMPLE_DATA_PATH = Path(__file__).parent / "sample_data" / "cars_sample.json"


def test_run_pipeline_two_snapshots_and_save_report(tmp_path):
    db_path = tmp_path / "cars.db"
    logs_dir = tmp_path / "logs"

    c1 = MockCollector(SAMPLE_DATA_PATH, snapshot_key="rulare_anterioara", source_name="mock_run1")
    summary1 = run_pipeline(
        collector=c1,
        db_path=db_path,
        save_report=False,
        emit_report=False,
    )
    assert summary1.collected_count == 15
    assert summary1.new_listings_count == 15
    assert summary1.price_changes_count == 15
    assert summary1.medians_calculated_count == 15
    assert summary1.price_drops == []
    assert summary1.report_path is None

    c2 = MockCollector(SAMPLE_DATA_PATH, snapshot_key="rulare_curenta", source_name="mock_run2")
    summary2 = run_pipeline(
        collector=c2,
        db_path=db_path,
        exclude_km_anomalies=True,
        save_report=True,
        logs_dir=logs_dir,
        emit_report=False,
    )
    assert summary2.collected_count == 15
    assert summary2.new_listings_count == 0
    # 4 scăderi + 1 creștere = 5 modificări de preț; cele 10 neschimbate nu au fost duplicate
    assert summary2.price_changes_count == 5
    assert len(summary2.price_drops) == 4
    assert len(summary2.km_anomalies) == 2
    assert summary2.report_path is not None
    assert summary2.report_path.exists()
    saved_text = summary2.report_path.read_text(encoding="utf-8")
    assert "SCĂDERI REALE DE PREȚ (4)" in saved_text
    assert "ANOMALII DE KILOMETRAJ" in saved_text


def test_cli_run_all_snapshots_with_json_log_file(tmp_path):
    db_path = tmp_path / "cli_cars.db"
    logs_dir = tmp_path / "logs"
    log_file = logs_dir / "tracker.jsonl"

    exit_code = main(
        [
            "--db",
            str(db_path),
            "--source",
            "mock",
            "--input",
            str(SAMPLE_DATA_PATH),
            "--run-all-snapshots",
            "--exclude-km-anomalies",
            "--save-report",
            "--logs-dir",
            str(logs_dir),
            "--log-file",
            str(log_file),
            "--log-format",
            "json",
        ]
    )

    assert exit_code == 0
    assert db_path.exists()
    assert log_file.exists()

    # Verificăm că logurile structurate JSON sunt valide linie cu linie
    log_lines = [line for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(log_lines) >= 6
    parsed_logs = [json.loads(line) for line in log_lines]
    assert all("timestamp" in entry and "level" in entry and "message" in entry for entry in parsed_logs)

    # Verificăm că raportul a fost salvat în logs/
    reports = list(logs_dir.glob("report_*.txt"))
    assert len(reports) == 1
    content = reports[0].read_text(encoding="utf-8")
    assert "Skoda Octavia 3 FL 2.0 TDI Style DSG" in content
    assert "BMW Seria 3 320d G20 Steptronic" in content

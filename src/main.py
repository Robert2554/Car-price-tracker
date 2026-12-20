"""Punct de intrare și pipeline complet pentru car-price-tracker.

Flux executat:
    colectare -> normalizare -> salvare în SQLite -> recalculare mediane
    (marcă/model/an ±1) -> detectare scăderi de preț, oferte sub mediană
    și anomalii de km -> afișare raport curat în terminal (+ salvare opțională în `logs/`).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from src.analyzer import (
    detect_km_anomalies,
    get_best_deals,
    get_price_drops,
    refresh_market_medians,
)
from src.collector import BaseCollector, CollectorError, HtmlCollector, MockCollector
from src.database import DEFAULT_DB_PATH, Database
from src.normalizer import normalize_listing

logger = logging.getLogger(__name__)
REPORT_LOGGER_NAME = "car_price_tracker.report"
DEFAULT_SAMPLE_JSON = Path("tests/sample_data/cars_sample.json")
DEFAULT_LOGS_DIR = Path("logs")


class StructuredTextFormatter(logging.Formatter):
    """Formatează logurile operaționale cu timestamp ISO-8601 și perechi `cheie=valoare`."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, tz=timezone.utc).replace(microsecond=0).isoformat()
        base = f"{ts} | {record.levelname:<8} | {record.name} | {record.getMessage()}"
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict) and fields:
            kv_pairs = " ".join(
                f"{key}={json.dumps(val, ensure_ascii=False)}"
                if isinstance(val, (str, list, dict))
                else f"{key}={val}"
                for key, val in fields.items()
            )
            base = f"{base} | {kv_pairs}"
        if record.exc_info:
            base = f"{base}\n{self.formatException(record.exc_info)}"
        return base


class StructuredJsonFormatter(logging.Formatter):
    """Formatează fiecare intrare de log ca JSON pe o singură linie (JSONL)."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc)
            .replace(microsecond=0)
            .isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict) and fields:
            payload.update(fields)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(
    level: str = "INFO",
    log_format: str = "text",
    log_file: str | Path | None = None,
) -> logging.Logger:
    """Configurează logging-ul structurat (operațional pe stderr/fișier + raport curat pe stdout)."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    formatter: logging.Formatter = (
        StructuredJsonFormatter() if log_format.lower() == "json" else StructuredTextFormatter()
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)
    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)
        handler.close()

    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setLevel(numeric_level)
    stderr_handler.setFormatter(formatter)
    root_logger.addHandler(stderr_handler)

    if log_file is not None:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
        file_handler.setLevel(numeric_level)
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)

    # Logger dedicat exclusiv raportului vizual din terminal (fără prefixe de log, fără `print`).
    report_logger = logging.getLogger(REPORT_LOGGER_NAME)
    report_logger.setLevel(logging.INFO)
    report_logger.propagate = False
    for handler in list(report_logger.handlers):
        report_logger.removeHandler(handler)
        handler.close()

    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setLevel(logging.INFO)
    stdout_handler.setFormatter(logging.Formatter("%(message)s"))
    report_logger.addHandler(stdout_handler)

    return report_logger


@dataclass
class PipelineSummary:
    """Rezumat structurat al unei rulări complete de pipeline."""

    source: str
    collected_count: int
    normalized_count: int
    skipped_count: int
    new_listings_count: int
    price_changes_count: int
    medians_calculated_count: int
    price_drops: list[dict[str, Any]]
    best_deals: list[dict[str, Any]]
    km_anomalies: list[dict[str, Any]]
    report_text: str
    report_path: Path | None


def format_report(
    source: str,
    db_path: str | Path,
    collected_count: int,
    new_listings_count: int,
    price_changes_count: int,
    medians_calculated_count: int,
    price_drops: Sequence[dict[str, Any]],
    best_deals: Sequence[dict[str, Any]],
    km_anomalies: Sequence[dict[str, Any]],
    generated_at: str | None = None,
) -> str:
    """Generează un raport text curat, lizibil în terminal și potrivit pentru salvare în `logs/`."""
    ts = generated_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    sep = "=" * 78
    sub_sep = "-" * 78

    lines: list[str] = [
        sep,
        "CAR-PRICE-TRACKER | RAPORT ANALIZĂ PIAȚĂ AUTO SH",
        sep,
        f"Data raport     : {ts}",
        f"Sursă colectare : {source}",
        f"Bază de date    : {db_path}",
        f"Sumar rulare    : colectate={collected_count} | noi={new_listings_count} "
        f"| modificări_preț={price_changes_count} | mediane_calculate={medians_calculated_count}",
        "",
        f"1. SCĂDERI REALE DE PREȚ ({len(price_drops)})",
        sub_sep,
    ]

    if not price_drops:
        lines.append("  Nu au fost detectate scăderi de preț față de rularea anterioară.")
    else:
        for idx, item in enumerate(price_drops, start=1):
            lines.append(
                f"  {idx}. {item['titlu']} ({item['an_fabricatie']}, {item['km']:,} km, {item['oras'] or 'N/A'})"
            )
            lines.append(
                f"     Preț: {item['pret_anterior']:,.0f} EUR -> {item['pret_curent']:,.0f} EUR "
                f"| Scădere: -{item['scadere_eur']:,.0f} EUR (-{item['scadere_pct']:.2f}%) "
                f"| Sursă: {item['sursa']}"
            )

    lines.extend(
        [
            "",
            f"2. TOP OFERTE SUB MEDIANA PIEȚEI ({len(best_deals)})",
            sub_sep,
        ]
    )

    if not best_deals:
        lines.append("  Nu există oferte sub mediana pieței (sau comparabile insuficiente).")
    else:
        for idx, deal in enumerate(best_deals, start=1):
            km_str = f"{deal['km']:,} km" if deal.get("km") is not None else "km N/A"
            lines.append(
                f"  {idx}. {deal['titlu']} ({deal['an_fabricatie']}, {km_str}, {deal['oras'] or 'N/A'})"
            )
            lines.append(
                f"     Preț: {deal['pret_eur']:,.0f} EUR vs mediană {deal['mediana_piata_eur']:,.0f} EUR "
                f"({deal['diferenta_fata_de_mediana_pct']:+.2f}%, "
                f"economie {deal['economie_fata_de_mediana_eur']:,.0f} EUR) "
                f"| Ajustat km: {deal['diferenta_ajustata_km_pct']:+.2f}% [{deal['semnal_km']}]"
            )

    lines.extend(
        [
            "",
            f"3. ANOMALII DE KILOMETRAJ DE VERIFICAT / FILTRAT ({len(km_anomalies)})",
            sub_sep,
        ]
    )

    if not km_anomalies:
        lines.append("  Nu au fost detectate anomalii de kilometraj.")
    else:
        for idx, anom in enumerate(km_anomalies, start=1):
            lines.append(
                f"  {idx}. [{anom['tip_anomalie']}] {anom['titlu']} ({anom['an_fabricatie']}) - {anom['km']:,} km"
            )
            lines.append(f"     {anom['motiv']}")

    lines.append(sep)
    return "\n".join(lines)


def save_report_to_logs(
    report_text: str,
    logs_dir: str | Path = DEFAULT_LOGS_DIR,
    source: str = "tracker",
) -> Path:
    """Salvează raportul într-un fișier timestamped din directorul `logs/`."""
    target_dir = Path(logs_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    safe_source = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in source)
    report_path = target_dir / f"report_{safe_source}_{stamp}.txt"
    report_path.write_text(report_text + "\n", encoding="utf-8")
    return report_path


def run_pipeline(
    collector: BaseCollector,
    db_path: str | Path = DEFAULT_DB_PATH,
    timestamp: str | None = None,
    year_tolerance: int = 1,
    min_comparables: int = 2,
    top_deals: int = 10,
    exclude_km_anomalies: bool = False,
    use_km_adjusted: bool = False,
    save_report: bool = False,
    logs_dir: str | Path = DEFAULT_LOGS_DIR,
    emit_report: bool = True,
) -> PipelineSummary:
    """Rulează pipeline-ul complet: colectare -> normalizare -> SQLite -> mediane -> analiză -> raport."""
    logger.info(
        "Pornire pipeline car-price-tracker",
        extra={"fields": {"source": collector.source_name, "db_path": str(db_path)}},
    )

    # 1. Colectare
    raw_listings = collector.collect()
    effective_timestamp = timestamp or collector.snapshot_timestamp

    # 2. Normalizare
    normalized_listings: list[dict[str, Any]] = []
    skipped_count = 0
    for idx, raw in enumerate(raw_listings):
        try:
            if not raw.get("id_extern"):
                raise ValueError("Lipsește câmpul obligatoriu 'id_extern'.")
            normalized_listings.append(normalize_listing(raw))
        except Exception as exc:  # noqa: BLE001
            skipped_count += 1
            logger.warning(
                "Anunț ignorat la normalizare",
                extra={"fields": {"index": idx, "error": str(exc)}},
            )

    logger.info(
        "Normalizare finalizată",
        extra={
            "fields": {
                "collected": len(raw_listings),
                "normalized": len(normalized_listings),
                "skipped": skipped_count,
            }
        },
    )

    # 3. Salvare în SQLite + 4. Recalculare mediane + 5. Analiză
    with Database(db_path) as db:
        upsert_results = db.upsert_many(normalized_listings, timestamp=effective_timestamp)
        new_count = sum(1 for r in upsert_results if r.is_new)
        changed_count = sum(1 for r in upsert_results if r.price_changed)

        logger.info(
            "Salvare în SQLite finalizată",
            extra={
                "fields": {
                    "db_path": str(db_path),
                    "processed": len(upsert_results),
                    "new_listings": new_count,
                    "price_changes": changed_count,
                }
            },
        )

        median_results = refresh_market_medians(
            db,
            year_tolerance=year_tolerance,
            min_comparables=min_comparables,
        )
        medians_calculated = sum(
            1 for ref in median_results.values() if ref.median_price_eur is not None
        )

        logger.info(
            "Recalculare mediane pe grupuri marcă/model/an finalizată",
            extra={
                "fields": {
                    "year_tolerance": year_tolerance,
                    "medians_calculated": medians_calculated,
                }
            },
        )

        price_drops = get_price_drops(db)
        best_deals = get_best_deals(
            db,
            top_n=top_deals,
            year_tolerance=year_tolerance,
            min_comparables=min_comparables,
            use_km_adjusted=use_km_adjusted,
            exclude_km_anomalies=exclude_km_anomalies,
        )
        km_anomalies = detect_km_anomalies(db, year_tolerance=year_tolerance)

    logger.info(
        "Analiză finalizată",
        extra={
            "fields": {
                "price_drops": len(price_drops),
                "best_deals": len(best_deals),
                "km_anomalies": len(km_anomalies),
            }
        },
    )

    # 6. Raport terminal + salvare opțională în logs/
    report_text = format_report(
        source=collector.source_name,
        db_path=db_path,
        collected_count=len(raw_listings),
        new_listings_count=new_count,
        price_changes_count=changed_count,
        medians_calculated_count=medians_calculated,
        price_drops=price_drops,
        best_deals=best_deals,
        km_anomalies=km_anomalies,
    )

    if emit_report:
        logging.getLogger(REPORT_LOGGER_NAME).info(report_text)

    report_path: Path | None = None
    if save_report:
        report_path = save_report_to_logs(
            report_text=report_text,
            logs_dir=logs_dir,
            source=collector.source_name,
        )
        logger.info(
            "Raport salvat pe disc",
            extra={"fields": {"report_path": str(report_path)}},
        )

    return PipelineSummary(
        source=collector.source_name,
        collected_count=len(raw_listings),
        normalized_count=len(normalized_listings),
        skipped_count=skipped_count,
        new_listings_count=new_count,
        price_changes_count=changed_count,
        medians_calculated_count=medians_calculated,
        price_drops=price_drops,
        best_deals=best_deals,
        km_anomalies=km_anomalies,
        report_text=report_text,
        report_path=report_path,
    )


def build_arg_parser() -> argparse.ArgumentParser:
    """Construiește parser-ul CLI pentru rularea pipeline-ului."""
    parser = argparse.ArgumentParser(
        prog="car-price-tracker",
        description="Pipeline local pentru monitorizarea prețurilor la anunțuri auto SH.",
    )
    parser.add_argument(
        "--db",
        default=os.environ.get("CAR_TRACKER_DB_PATH", str(DEFAULT_DB_PATH)),
        help="Calea către baza de date SQLite (implicit: CAR_TRACKER_DB_PATH sau cars.db).",
    )
    parser.add_argument(
        "--source",
        choices=("mock", "html"),
        default="mock",
        help="Tipul de colector folosit (implicit: mock).",
    )
    parser.add_argument(
        "--input",
        default=str(DEFAULT_SAMPLE_JSON),
        help="Calea fișierului JSON pentru MockCollector.",
    )
    parser.add_argument(
        "--snapshot",
        default=None,
        help="Cheia de snapshot din JSON (ex: rulare_anterioara, rulare_curenta).",
    )
    parser.add_argument(
        "--run-all-snapshots",
        action="store_true",
        help="Rulează secvențial 'rulare_anterioara' și 'rulare_curenta' (demo offline complet).",
    )
    parser.add_argument(
        "--url",
        action="append",
        dest="urls",
        default=[],
        help="URL de colectat pentru HtmlCollector (poate fi specificat de mai multe ori).",
    )
    parser.add_argument(
        "--source-name",
        default=None,
        help="Numele sursei salvat în baza de date.",
    )
    parser.add_argument(
        "--top-deals",
        type=int,
        default=10,
        help="Numărul maxim de oferte sub mediană afișate în raport (implicit: 10).",
    )
    parser.add_argument(
        "--exclude-km-anomalies",
        action="store_true",
        help="Exclude anunțurile cu anomalii de km din topul ofertelor.",
    )
    parser.add_argument(
        "--use-km-adjusted",
        action="store_true",
        help="Ordonează topul ofertelor după diferența ajustată în funcție de km.",
    )
    parser.add_argument(
        "--save-report",
        action="store_true",
        help="Salvează raportul final într-un fișier din folderul logs/.",
    )
    parser.add_argument(
        "--logs-dir",
        default=str(DEFAULT_LOGS_DIR),
        help="Folderul în care sunt salvate rapoartele și logurile (implicit: logs).",
    )
    parser.add_argument(
        "--log-file",
        default=None,
        help="Calea opțională a unui fișier pentru logurile structurate (ex: logs/tracker.log).",
    )
    parser.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        default="INFO",
        help="Nivelul de detaliere al logurilor (implicit: INFO).",
    )
    parser.add_argument(
        "--log-format",
        choices=("text", "json"),
        default="text",
        help="Formatul logurilor structurate: text sau json (implicit: text).",
    )
    parser.add_argument(
        "--interval-seconds",
        type=int,
        default=0,
        help="Dacă este > 0, rulează periodic pipeline-ul la acest interval în secunde (ex: 21600 = 6h).",
    )
    return parser


def _execute_once(args: argparse.Namespace) -> int:
    """Execută un singur ciclu complet al pipeline-ului conform argumentelor CLI."""
    if args.source == "mock":
        source_name = args.source_name or "mock"
        if args.run_all_snapshots:
            for idx, snap in enumerate(("rulare_anterioara", "rulare_curenta")):
                is_last = idx == 1
                collector = MockCollector(
                    json_path=args.input,
                    snapshot_key=snap,
                    source_name=f"{source_name}_{snap}",
                )
                run_pipeline(
                    collector=collector,
                    db_path=args.db,
                    top_deals=args.top_deals,
                    exclude_km_anomalies=args.exclude_km_anomalies,
                    use_km_adjusted=args.use_km_adjusted,
                    save_report=args.save_report and is_last,
                    logs_dir=args.logs_dir,
                    emit_report=is_last,
                )
        else:
            collector = MockCollector(
                json_path=args.input,
                snapshot_key=args.snapshot,
                source_name=source_name,
            )
            run_pipeline(
                collector=collector,
                db_path=args.db,
                top_deals=args.top_deals,
                exclude_km_anomalies=args.exclude_km_anomalies,
                use_km_adjusted=args.use_km_adjusted,
                save_report=args.save_report,
                logs_dir=args.logs_dir,
                emit_report=True,
            )
        return 0

    if not args.urls:
        logger.error(
            "Lipsește cel puțin un argument --url pentru sursa 'html'",
            extra={"fields": {"source": "html"}},
        )
        return 2

    with HtmlCollector(
        source_name=args.source_name or "html",
        urls=args.urls,
    ) as collector:
        run_pipeline(
            collector=collector,
            db_path=args.db,
            top_deals=args.top_deals,
            exclude_km_anomalies=args.exclude_km_anomalies,
            use_km_adjusted=args.use_km_adjusted,
            save_report=args.save_report,
            logs_dir=args.logs_dir,
            emit_report=True,
        )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Punctul principal de execuție CLI (rulare unică sau periodică cu oprire grațioasă)."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    configure_logging(
        level=args.log_level,
        log_format=args.log_format,
        log_file=args.log_file,
    )

    if args.interval_seconds <= 0:
        try:
            return _execute_once(args)
        except CollectorError as exc:
            logger.error("Eroare de colectare", extra={"fields": {"error": str(exc)}})
            return 1
        except Exception:  # noqa: BLE001
            logger.exception("Eroare neașteptată în pipeline")
            return 1

    stop_event = threading.Event()

    def _handle_stop(signum: int, _frame: Any) -> None:
        logger.info("Semnal de oprire primit; închidere grațioasă", extra={"fields": {"signal": signum}})
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_stop)

    logger.info(
        "Pornire mod periodic tracker",
        extra={"fields": {"interval_seconds": args.interval_seconds, "db_path": args.db}},
    )

    while not stop_event.is_set():
        try:
            rc = _execute_once(args)
            if rc == 2:
                return rc
        except CollectorError as exc:
            logger.error("Eroare de colectare în ciclul periodic", extra={"fields": {"error": str(exc)}})
        except Exception:  # noqa: BLE001
            logger.exception("Eroare neașteptată în ciclul periodic")

        logger.info(
            "Așteptare până la următorul ciclu",
            extra={"fields": {"sleep_seconds": args.interval_seconds}},
        )
        stop_event.wait(args.interval_seconds)

    logger.info("Tracker oprit curat")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

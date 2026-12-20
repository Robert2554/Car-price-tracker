"""Analiză de piață pentru car-price-tracker.

Oferă funcții pentru:
- identificarea mașinilor cărora le-a scăzut prețul față de ultima înregistrare;
- top cele mai bune oferte aflate sub mediana pieței (aceeași marcă/model/an ±1);
- detectarea anunțurilor cu kilometraj neobișnuit de mic sau mare față de grup;
- recalcularea și salvarea scorurilor față de mediană în `price_history`.
"""

from __future__ import annotations

import statistics
from datetime import datetime
from typing import Any

from src.database import Database
from src.normalizer import (
    ReferencePriceResult,
    calculate_reference_price,
    convert_to_eur,
    find_comparable_listings,
)


def refresh_market_medians(
    db: Database,
    year_tolerance: int = 1,
    min_comparables: int = 2,
    km_adjustment_eur_per_10k: float = 350.0,
) -> dict[str, ReferencePriceResult]:
    """Recalculează diferența față de mediană pentru anunțurile active și o salvează în `price_history`."""
    active_listings = db.get_listings_with_latest_price(active_only=True)
    results: dict[str, ReferencePriceResult] = {}

    for listing in active_listings:
        ref = calculate_reference_price(
            target=listing,
            listings=active_listings,
            year_tolerance=year_tolerance,
            min_comparables=min_comparables,
            km_adjustment_eur_per_10k=km_adjustment_eur_per_10k,
        )
        results[str(listing["id_extern"])] = ref

        price_history_id = listing.get("price_history_id")
        if price_history_id is not None:
            db.update_median_diff(int(price_history_id), ref.diferenta_fata_de_mediana_pct)

    return results


def get_price_drops(
    db: Database,
    min_drop_eur: float = 0.01,
    active_only: bool = True,
) -> list[dict[str, Any]]:
    """Returnează mașinile cărora le-a scăzut prețul față de înregistrarea anterioară.

    Rezultatele includ diferența atât în EUR, cât și procentual (`scadere_eur`,
    `scadere_pct`, `diferenta_eur`, `diferenta_pct`), ordonate descrescător după
    procentul de scădere.
    """
    listings = db.get_all_listings(active_only=active_only)
    drops: list[dict[str, Any]] = []

    for listing in listings:
        history = db.get_price_history(int(listing["id"]))
        if len(history) < 2:
            continue

        prev_entry = history[-2]
        curr_entry = history[-1]
        first_entry = history[0]

        prev_eur = convert_to_eur(float(prev_entry["pret"]), str(prev_entry["moneda"]))
        curr_eur = convert_to_eur(float(curr_entry["pret"]), str(curr_entry["moneda"]))
        first_eur = convert_to_eur(float(first_entry["pret"]), str(first_entry["moneda"]))

        if prev_eur is None or curr_eur is None or prev_eur <= 0:
            continue

        drop_eur = round(prev_eur - curr_eur, 2)
        if drop_eur < min_drop_eur:
            continue

        drop_pct = round((drop_eur / prev_eur) * 100.0, 2)
        total_drop_eur = round(first_eur - curr_eur, 2) if first_eur is not None else drop_eur
        total_drop_pct = (
            round((total_drop_eur / first_eur) * 100.0, 2)
            if first_eur is not None and first_eur > 0
            else drop_pct
        )

        drops.append(
            {
                "listing_id": int(listing["id"]),
                "id_extern": listing["id_extern"],
                "sursa": listing["sursa"],
                "titlu": listing["titlu"],
                "url": listing["url"],
                "marca": listing["marca"],
                "model": listing["model"],
                "an_fabricatie": listing["an_fabricatie"],
                "km": listing["km"],
                "oras": listing["oras"],
                "pret_anterior": round(prev_eur, 2),
                "pret_curent": round(curr_eur, 2),
                "moneda": "EUR",
                "scadere_eur": drop_eur,
                "scadere_pct": drop_pct,
                "diferenta_eur": round(-drop_eur, 2),
                "diferenta_pct": round(-drop_pct, 2),
                "data_anterioara": prev_entry["data_inregistrare"],
                "data_curenta": curr_entry["data_inregistrare"],
                "pret_initial": round(first_eur, 2) if first_eur is not None else round(prev_eur, 2),
                "scadere_totala_eur": total_drop_eur,
                "scadere_totala_pct": total_drop_pct,
                "numar_inregistrari_pret": len(history),
            }
        )

    drops.sort(key=lambda item: (item["scadere_pct"], item["scadere_eur"]), reverse=True)
    return drops


def detect_km_anomalies(
    db: Database,
    year_tolerance: int = 1,
    low_ratio: float = 0.45,
    high_ratio: float = 1.65,
    min_peer_count: int = 2,
    reference_year: int | None = None,
    active_only: bool = True,
) -> list[dict[str, Any]]:
    """Detectează anunțurile cu kilometraj neobișnuit de mic sau mare față de media grupului.

    Compară fiecare mașină cu perechile comparabile (aceeași marcă, model și an ±`year_tolerance`,
    excluzând anunțul curent din calculul mediei/medianei pentru a evita mascarea outlierilor
    pe eșantioane mici). Dacă grupul are prea puține perechi, aplică o verificare pe km/an.
    """
    listings = db.get_listings_with_latest_price(active_only=active_only)
    ref_year = reference_year if reference_year is not None else datetime.now().year
    anomalies: list[dict[str, Any]] = []

    for listing in listings:
        km = listing.get("km")
        if km is None:
            continue
        km_int = int(km)

        peers = find_comparable_listings(
            target=listing,
            listings=listings,
            year_tolerance=year_tolerance,
            exclude_self=True,
        )
        peer_kms = [int(p["km"]) for p in peers if p.get("km") is not None]

        anomaly_type: str | None = None
        peer_mean: float | None = None
        peer_median: float | None = None
        ratio_vs_mean: float | None = None
        diff_vs_mean_pct: float | None = None
        reason = ""

        if len(peer_kms) >= min_peer_count:
            peer_mean = round(float(statistics.mean(peer_kms)), 1)
            peer_median = round(float(statistics.median(peer_kms)), 1)
            if peer_mean > 0:
                ratio_vs_mean = round(km_int / peer_mean, 2)
                diff_vs_mean_pct = round(((km_int - peer_mean) / peer_mean) * 100.0, 2)

            if peer_median > 0 and km_int < peer_median * low_ratio and (peer_median - km_int) >= 30_000:
                anomaly_type = "km_neobisnuit_de_mici"
                reason = (
                    f"Kilometraj neobișnuit de mic ({km_int:,} km vs media grupului "
                    f"{int(round(peer_mean)):,} km; posibilă eroare de tastare sau km dați înapoi)."
                )
            elif peer_median > 0 and km_int > peer_median * high_ratio and (km_int - peer_median) >= 50_000:
                anomaly_type = "km_neobisnuit_de_mari"
                reason = (
                    f"Kilometraj neobișnuit de mare ({km_int:,} km vs media grupului "
                    f"{int(round(peer_mean)):,} km; posibil vehicul de flotă/taxi sau uzură ridicată)."
                )
        else:
            an = listing.get("an_fabricatie")
            if an is not None:
                age_years = max(1, ref_year - int(an))
                km_per_year = km_int / age_years
                if age_years >= 3 and km_per_year < 3_000:
                    anomaly_type = "km_neobisnuit_de_mici"
                    reason = (
                        f"Kilometraj anual extrem de mic ({int(round(km_per_year)):,} km/an "
                        f"pentru o mașină din {an})."
                    )
                elif km_per_year > 55_000 or km_int > 450_000:
                    anomaly_type = "km_neobisnuit_de_mari"
                    reason = (
                        f"Kilometraj anual extrem de mare ({int(round(km_per_year)):,} km/an "
                        f"pentru o mașină din {an})."
                    )

        if anomaly_type is not None:
            anomalies.append(
                {
                    "listing_id": int(listing["id"]),
                    "id_extern": listing["id_extern"],
                    "sursa": listing["sursa"],
                    "titlu": listing["titlu"],
                    "url": listing["url"],
                    "marca": listing["marca"],
                    "model": listing["model"],
                    "an_fabricatie": listing["an_fabricatie"],
                    "km": km_int,
                    "pret": listing.get("pret"),
                    "moneda": listing.get("moneda"),
                    "tip_anomalie": anomaly_type,
                    "medie_km_grup": peer_mean,
                    "mediana_km_grup": peer_median,
                    "raport_fata_de_medie": ratio_vs_mean,
                    "abatere_fata_de_medie_pct": diff_vs_mean_pct,
                    "numar_perechi_comparate": len(peer_kms),
                    "motiv": reason,
                }
            )

    anomalies.sort(
        key=lambda item: abs(item["abatere_fata_de_medie_pct"] or 0.0),
        reverse=True,
    )
    return anomalies


def get_best_deals(
    db: Database,
    top_n: int = 10,
    max_diff_pct: float = 0.0,
    year_tolerance: int = 1,
    min_comparables: int = 2,
    use_km_adjusted: bool = False,
    exclude_km_anomalies: bool = False,
    km_adjustment_eur_per_10k: float = 350.0,
) -> list[dict[str, Any]]:
    """Returnează top cele mai bune oferte aflate sub mediana pieței pentru aceeași marcă/model/an.

    Parametri utili:
    - `max_diff_pct`: prag maxim al diferenței față de mediană (ex: `0.0` = orice ofertă strict
      sub mediană; `-5.0` = cel puțin 5% sub mediană).
    - `use_km_adjusted`: dacă este `True`, ordonează și filtrează după diferența ajustată cu km.
    - `exclude_km_anomalies`: dacă este `True`, exclude automat anunțurile semnalate ca anomalii de km.
    """
    listings = db.get_listings_with_latest_price(active_only=True)
    anomalous_ids: set[str] = set()
    if exclude_km_anomalies:
        anomalous_ids = {
            str(a["id_extern"])
            for a in detect_km_anomalies(db, year_tolerance=year_tolerance, active_only=True)
        }

    deals: list[dict[str, Any]] = []
    for listing in listings:
        ext_id = str(listing["id_extern"])
        if ext_id in anomalous_ids:
            continue

        price_eur = convert_to_eur(
            float(listing["pret"]) if listing.get("pret") is not None else None,
            str(listing.get("moneda") or "EUR"),
        )
        if price_eur is None:
            continue

        ref = calculate_reference_price(
            target=listing,
            listings=listings,
            year_tolerance=year_tolerance,
            min_comparables=min_comparables,
            km_adjustment_eur_per_10k=km_adjustment_eur_per_10k,
        )
        score_pct = (
            ref.diferenta_ajustata_km_pct
            if use_km_adjusted
            else ref.diferenta_fata_de_mediana_pct
        )
        if score_pct is None or ref.median_price_eur is None:
            continue

        # Ofertă sub mediană înseamnă scor strict negativ și <= pragul cerut.
        if score_pct >= 0.0 or score_pct > max_diff_pct:
            continue

        deals.append(
            {
                "listing_id": int(listing["id"]),
                "id_extern": ext_id,
                "sursa": listing["sursa"],
                "titlu": listing["titlu"],
                "url": listing["url"],
                "marca": listing["marca"],
                "model": listing["model"],
                "an_fabricatie": listing["an_fabricatie"],
                "km": listing["km"],
                "combustibil": listing["combustibil"],
                "cutie_viteze": listing["cutie_viteze"],
                "oras": listing["oras"],
                "pret_eur": round(price_eur, 2),
                "mediana_piata_eur": ref.median_price_eur,
                "pret_referinta_ajustat_km_eur": ref.km_adjusted_reference_price_eur,
                "diferenta_fata_de_mediana_pct": ref.diferenta_fata_de_mediana_pct,
                "diferenta_ajustata_km_pct": ref.diferenta_ajustata_km_pct,
                "economie_fata_de_mediana_eur": round(ref.median_price_eur - price_eur, 2),
                "semnal_km": ref.km_signal,
                "numar_comparabile": ref.comparables_count,
            }
        )

    sort_field = "diferenta_ajustata_km_pct" if use_km_adjusted else "diferenta_fata_de_mediana_pct"
    deals.sort(key=lambda item: (item[sort_field], -item["economie_fata_de_mediana_eur"]))
    return deals[:top_n]

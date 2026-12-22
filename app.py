"""Dashboard web local Streamlit pentru car-price-tracker, conectat la `cars.db`.

Pornire locală:
    streamlit run app.py
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

import altair as alt
import pandas as pd
import streamlit as st

from src.analyzer import detect_km_anomalies, get_price_drops
from src.collector import MockCollector
from src.database import DEFAULT_DB_PATH, Database
from src.main import run_pipeline
from src.normalizer import (
    calculate_reference_price,
    convert_to_eur,
    find_comparable_listings,
)

DEFAULT_SAMPLE_JSON = Path("tests/sample_data/cars_sample.json")

FUEL_LABELS_EN: dict[str, str] = {
    "Diesel": "Diesel",
    "Benzină": "Petrol",
    "Hibrid": "Hybrid",
    "Benzină + GPL": "Petrol + LPG",
    "Electric": "Electric",
    "Unknown": "Unknown",
}

TRANSMISSION_LABELS_EN: dict[str, str] = {
    "Automată": "Automatic",
    "Manuală": "Manual",
    "Unknown": "Unknown",
}

KM_SIGNAL_LABELS_EN: dict[str, str] = {
    "km_normali": "Normal mileage",
    "km_sub_mediana": "Below median km",
    "km_mult_peste_mediana": "Well above median km",
    "km_necunoscut": "Unknown mileage",
    "comparabile_insuficiente": "Insufficient comparables",
}


def _display_fuel(value: Any) -> str:
    if value is None or pd.isna(value):
        return "Unknown"
    text = str(value)
    return FUEL_LABELS_EN.get(text, text)


def _display_transmission(value: Any) -> str:
    if value is None or pd.isna(value):
        return "Unknown"
    text = str(value)
    return TRANSMISSION_LABELS_EN.get(text, text)


def _display_km_signal(value: Any) -> str:
    if value is None or pd.isna(value):
        return "N/A"
    text = str(value)
    return KM_SIGNAL_LABELS_EN.get(text, text)


def _format_anomaly_reason_en(anomaly: dict[str, Any] | None) -> str | None:
    if anomaly is None:
        return None
    anomaly_type = anomaly.get("tip_anomalie")
    km = anomaly.get("km")
    peer_mean = anomaly.get("medie_km_grup")
    year = anomaly.get("an_fabricatie")

    if km is not None and peer_mean is not None:
        if anomaly_type == "km_neobisnuit_de_mici":
            return (
                f"Unusually low mileage ({int(km):,} km vs. group average "
                f"{int(round(float(peer_mean))):,} km; possible typo or odometer rollback)."
            )
        if anomaly_type == "km_neobisnuit_de_mari":
            return (
                f"Unusually high mileage ({int(km):,} km vs. group average "
                f"{int(round(float(peer_mean))):,} km; possible fleet/taxi vehicle or heavy wear)."
            )

    if km is not None and year is not None:
        if anomaly_type == "km_neobisnuit_de_mici":
            return f"Extremely low annual mileage ({int(km):,} km for a {year} car)."
        if anomaly_type == "km_neobisnuit_de_mari":
            return f"Extremely high annual mileage ({int(km):,} km for a {year} car)."

    return str(anomaly.get("motiv") or "Mileage anomaly detected.")


def parse_iso_datetime(value: str | None) -> datetime | None:
    """Parsează un timestamp ISO-8601 în `datetime` cu fus orar UTC."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_eur(value: float | None) -> str:
    """Formatează o sumă în EUR cu separator de mii (ex: `14.500 €`)."""
    if value is None or pd.isna(value):
        return "N/A"
    return f"{value:,.0f} €".replace(",", ".")


def format_km(value: float | int | None) -> str:
    """Formatează kilometrajul cu separator de mii (ex: `145.000 km`)."""
    if value is None or pd.isna(value):
        return "N/A"
    return f"{value:,.0f} km".replace(",", ".")


def load_dashboard_data(
    db_path: str | Path = DEFAULT_DB_PATH,
    year_tolerance: int = 1,
) -> tuple[pd.DataFrame, dict[int, list[dict[str, Any]]]]:
    """Încarcă anunțurile active din SQLite și le îmbogățește cu scăderi, mediane și anomalii."""
    path = Path(db_path)
    if not path.exists():
        return pd.DataFrame(), {}

    with Database(path) as db:
        active_listings = db.get_listings_with_latest_price(active_only=True)
        if not active_listings:
            return pd.DataFrame(), {}

        drops_by_id = {
            int(item["listing_id"]): item for item in get_price_drops(db, active_only=True)
        }
        anomalies_by_id = {
            int(item["listing_id"]): item
            for item in detect_km_anomalies(db, year_tolerance=year_tolerance, active_only=True)
        }
        histories_by_id: dict[int, list[dict[str, Any]]] = {
            int(listing["id"]): db.get_price_history(int(listing["id"]))
            for listing in active_listings
        }

    rows: list[dict[str, Any]] = []
    for listing in active_listings:
        listing_id = int(listing["id"])
        raw_pret = listing.get("pret")
        moneda = str(listing.get("moneda") or "EUR").upper()
        pret_eur = (
            convert_to_eur(float(raw_pret), moneda) if raw_pret is not None else None
        )

        ref = calculate_reference_price(
            target=listing,
            listings=active_listings,
            year_tolerance=year_tolerance,
        )
        drop = drops_by_id.get(listing_id)
        anomaly = anomalies_by_id.get(listing_id)

        if drop is not None:
            drop_eur = float(drop["scadere_eur"])
            drop_pct = float(drop["scadere_pct"])
            scadere_label = f"▼ -{format_eur(drop_eur)} (-{drop_pct:.1f}%)"
        else:
            drop_eur = 0.0
            drop_pct = 0.0
            scadere_label = "—"

        rows.append(
            {
                "listing_id": listing_id,
                "id_extern": listing["id_extern"],
                "titlu": listing["titlu"],
                "marca": listing.get("marca") or "Unknown",
                "model": listing.get("model") or "Unknown",
                "an_fabricatie": listing.get("an_fabricatie"),
                "km": listing.get("km"),
                "pret_eur": pret_eur,
                "moneda": moneda,
                "combustibil": listing.get("combustibil") or "Unknown",
                "cutie_viteze": listing.get("cutie_viteze") or "Unknown",
                "oras": listing.get("oras") or "N/A",
                "sursa": listing.get("sursa") or "unknown",
                "url": listing.get("url") or "",
                "data_prima_aparitie": listing.get("data_prima_aparitie"),
                "ultima_verificare": listing.get("ultima_verificare"),
                "are_scadere_pret": drop is not None,
                "pret_anterior": float(drop["pret_anterior"]) if drop is not None else None,
                "scadere_eur": drop_eur,
                "scadere_pct": drop_pct,
                "scadere_label": scadere_label,
                "data_ultimei_scaderi": drop["data_curenta"] if drop is not None else None,
                "mediana_piata_eur": ref.median_price_eur,
                "diferenta_fata_de_mediana_pct": ref.diferenta_fata_de_mediana_pct,
                "diferenta_ajustata_km_pct": ref.diferenta_ajustata_km_pct,
                "semnal_km": ref.km_signal,
                "numar_comparabile": ref.comparables_count,
                "anomalie_km": anomaly["tip_anomalie"] if anomaly is not None else None,
                "motiv_anomalie": _format_anomaly_reason_en(anomaly),
            }
        )

    df = pd.DataFrame(rows)
    return df, histories_by_id


def apply_filters(
    df: pd.DataFrame,
    *,
    marci: Sequence[str] | None = None,
    modele: Sequence[str] | None = None,
    an_range: tuple[int, int] | None = None,
    km_range: tuple[int, int] | None = None,
    combustibili: Sequence[str] | None = None,
    cutii: Sequence[str] | None = None,
    pret_range: tuple[float, float] | None = None,
    surse: Sequence[str] | None = None,
    only_price_drops: bool = False,
    exclude_km_anomalies: bool = False,
) -> pd.DataFrame:
    """Aplică filtrele selectate din bara laterală asupra DataFrame-ului de anunțuri."""
    if df.empty:
        return df.copy()

    mask = pd.Series(True, index=df.index)

    if marci:
        mask &= df["marca"].isin(marci)
    if modele:
        mask &= df["model"].isin(modele)
    if combustibili:
        mask &= df["combustibil"].isin(combustibili)
    if cutii:
        mask &= df["cutie_viteze"].isin(cutii)
    if surse:
        mask &= df["sursa"].isin(surse)

    if an_range is not None:
        low, high = an_range
        mask &= df["an_fabricatie"].notna() & df["an_fabricatie"].between(low, high)
    if km_range is not None:
        low, high = km_range
        mask &= df["km"].notna() & df["km"].between(low, high)
    if pret_range is not None:
        low, high = pret_range
        mask &= df["pret_eur"].notna() & df["pret_eur"].between(low, high)

    if only_price_drops:
        mask &= df["are_scadere_pret"] == True  # noqa: E712
    if exclude_km_anomalies:
        mask &= df["anomalie_km"].isna()

    return df.loc[mask].reset_index(drop=True)


def compute_kpis(
    df: pd.DataFrame,
    reference_time: datetime | None = None,
    recent_days: int = 7,
) -> dict[str, Any]:
    """Calculează KPI-urile afișate în partea de sus a dashboard-ului."""
    if df.empty:
        return {
            "total_active": 0,
            "median_price_eur": None,
            "avg_km": None,
            "recent_price_drops_7d": 0,
        }

    now = reference_time or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoff = now - timedelta(days=recent_days)

    prices = df["pret_eur"].dropna()
    kms = df["km"].dropna()

    recent_drops = 0
    dropped_rows = df.loc[df["are_scadere_pret"] == True]  # noqa: E712
    for ts_str in dropped_rows["data_ultimei_scaderi"]:
        dt = parse_iso_datetime(ts_str)
        if dt is not None and dt >= cutoff:
            recent_drops += 1

    return {
        "total_active": int(len(df)),
        "median_price_eur": round(float(prices.median()), 2) if not prices.empty else None,
        "avg_km": round(float(kms.mean()), 1) if not kms.empty else None,
        "recent_price_drops_7d": recent_drops,
    }


def build_price_history_df(history: Sequence[dict[str, Any]]) -> pd.DataFrame:
    """Construiește DataFrame-ul cronologic pentru graficul de evoluție a prețului."""
    records: list[dict[str, Any]] = []
    for entry in history:
        pret_eur = convert_to_eur(float(entry["pret"]), str(entry.get("moneda") or "EUR"))
        dt = parse_iso_datetime(entry.get("data_inregistrare"))
        if pret_eur is None or dt is None:
            continue
        records.append(
            {
                "data": dt,
                "data_label": dt.strftime("%Y-%m-%d %H:%M"),
                "pret_eur": pret_eur,
                "moneda": str(entry.get("moneda") or "EUR").upper(),
            }
        )
    if not records:
        return pd.DataFrame(columns=["data", "data_label", "pret_eur", "moneda"])
    return pd.DataFrame(records).sort_values("data").reset_index(drop=True)


def build_comparable_scatter_df(
    all_df: pd.DataFrame,
    selected_listing_id: int,
    year_tolerance: int = 1,
) -> tuple[pd.DataFrame, float | None]:
    """Extrage mașinile similare (marcă/model/an ±1) pentru graficul scatter `km vs. preț`."""
    if all_df.empty:
        return pd.DataFrame(), None

    selected_matches = all_df.loc[all_df["listing_id"] == selected_listing_id]
    if selected_matches.empty:
        return pd.DataFrame(), None

    selected_row = selected_matches.iloc[0]
    records = [
        {
            "id": int(r["listing_id"]),
            "id_extern": r["id_extern"],
            "titlu": r["titlu"],
            "marca": r["marca"],
            "model": r["model"],
            "an_fabricatie": r["an_fabricatie"],
            "km": r["km"],
            "pret": r["pret_eur"],
            "moneda": "EUR",
            "oras": r["oras"],
            "sursa": r["sursa"],
        }
        for _, r in all_df.iterrows()
    ]
    target_record = next(item for item in records if item["id"] == selected_listing_id)
    comparables = find_comparable_listings(
        target=target_record,
        listings=records,
        year_tolerance=year_tolerance,
        exclude_self=False,
    )

    scatter_rows: list[dict[str, Any]] = []
    for item in comparables:
        if item["km"] is None or item["pret"] is None:
            continue
        is_selected = int(item["id"]) == selected_listing_id
        scatter_rows.append(
            {
                "listing_id": int(item["id"]),
                "titlu": item["titlu"],
                "an_fabricatie": item["an_fabricatie"],
                "km": int(item["km"]),
                "pret_eur": float(item["pret"]),
                "oras": item["oras"],
                "sursa": item["sursa"],
                "categorie": "Selected car" if is_selected else "Comparable cars",
            }
        )

    scatter_df = pd.DataFrame(scatter_rows)
    median_val = (
        float(selected_row["mediana_piata_eur"])
        if pd.notna(selected_row["mediana_piata_eur"])
        else (float(scatter_df["pret_eur"].median()) if not scatter_df.empty else None)
    )
    return scatter_df, median_val


def create_price_history_chart(history_df: pd.DataFrame) -> alt.Chart:
    """Construiește graficul compact de evoluție a prețului în timp."""
    min_p = float(history_df["pret_eur"].min())
    max_p = float(history_df["pret_eur"].max())
    padding = max(400.0, (max_p - min_p) * 0.2)
    y_domain = [max(0.0, min_p - padding), max_p + padding]

    base = alt.Chart(history_df).encode(
        x=alt.X("data:T", title="Recorded date", axis=alt.Axis(format="%d %b %Y")),
        y=alt.Y(
            "pret_eur:Q",
            title="Price (EUR)",
            scale=alt.Scale(domain=y_domain),
        ),
        tooltip=[
            alt.Tooltip("data_label:N", title="Date"),
            alt.Tooltip("pret_eur:Q", title="Price (EUR)", format=",.0f"),
        ],
    )

    line = base.mark_line(color="#1d3557", strokeWidth=2.5)
    points = base.mark_point(color="#e63946", filled=True, size=90)
    return (line + points).properties(height=270).interactive()


def create_km_price_scatter_chart(
    scatter_df: pd.DataFrame,
    median_price_eur: float | None = None,
) -> alt.Chart:
    """Construiește graficul scatter `km vs. preț` cu mașina selectată evidențiată."""
    peers = scatter_df.loc[scatter_df["categorie"] == "Comparable cars"]
    selected = scatter_df.loc[scatter_df["categorie"] == "Selected car"]

    min_p = float(scatter_df["pret_eur"].min())
    max_p = float(scatter_df["pret_eur"].max())
    pad_p = max(500.0, (max_p - min_p) * 0.15)
    y_scale = alt.Scale(domain=[max(0.0, min_p - pad_p), max_p + pad_p])

    tooltip_fields = [
        alt.Tooltip("titlu:N", title="Listing"),
        alt.Tooltip("an_fabricatie:O", title="Year"),
        alt.Tooltip("km:Q", title="Mileage", format=",.0f"),
        alt.Tooltip("pret_eur:Q", title="Price (EUR)", format=",.0f"),
        alt.Tooltip("oras:N", title="City"),
        alt.Tooltip("sursa:N", title="Source"),
    ]

    layers: list[alt.Chart] = []

    if median_price_eur is not None:
        rule_df = pd.DataFrame({"mediana": [median_price_eur]})
        median_rule = (
            alt.Chart(rule_df)
            .mark_rule(color="#2a9d8f", strokeDash=[6, 4], strokeWidth=2)
            .encode(
                y=alt.Y("mediana:Q", scale=y_scale),
                tooltip=[alt.Tooltip("mediana:Q", title="Market median (EUR)", format=",.0f")],
            )
        )
        layers.append(median_rule)

    if not peers.empty:
        peer_points = (
            alt.Chart(peers)
            .mark_circle(size=95, opacity=0.75)
            .encode(
                x=alt.X("km:Q", title="Mileage (km)", axis=alt.Axis(format=",.0f")),
                y=alt.Y("pret_eur:Q", title="Price (EUR)", scale=y_scale),
                color=alt.Color(
                    "categorie:N",
                    title="Legend",
                    scale=alt.Scale(
                        domain=["Comparable cars", "Selected car"],
                        range=["#457b9d", "#e63946"],
                    ),
                ),
                tooltip=tooltip_fields,
            )
        )
        layers.append(peer_points)

    if not selected.empty:
        selected_point = (
            alt.Chart(selected)
            .mark_point(shape="diamond", size=240, filled=True, stroke="white", strokeWidth=1.5)
            .encode(
                x=alt.X("km:Q", title="Mileage (km)", axis=alt.Axis(format=",.0f")),
                y=alt.Y("pret_eur:Q", title="Price (EUR)", scale=y_scale),
                color=alt.Color(
                    "categorie:N",
                    title="Legend",
                    scale=alt.Scale(
                        domain=["Comparable cars", "Selected car"],
                        range=["#457b9d", "#e63946"],
                    ),
                ),
                tooltip=tooltip_fields,
            )
        )
        layers.append(selected_point)

    return alt.layer(*layers).properties(height=270).interactive()


def _style_table(display_df: pd.DataFrame) -> Any:
    """Evidențiază vizual scăderile de preț și diferența față de mediana pieței."""

    def highlight_median_diff(val: Any) -> str:
        if val is None or pd.isna(val):
            return ""
        v = float(val)
        if v <= -8.0:
            return "background-color: rgba(42, 157, 143, 0.25); color: #1b6b61; font-weight: 600;"
        if v < 0:
            return "background-color: rgba(42, 157, 143, 0.12);"
        if v >= 10.0:
            return "background-color: rgba(230, 57, 70, 0.18); color: #a8202c;"
        return ""

    def highlight_drop(val: Any) -> str:
        if isinstance(val, str) and val.startswith("▼"):
            return "background-color: rgba(46, 204, 113, 0.22); color: #186a3b; font-weight: 600;"
        return ""

    styler = display_df.style
    if "vs. Median (%)" in display_df.columns:
        styler = styler.map(highlight_median_diff, subset=["vs. Median (%)"])
    if "Price drop" in display_df.columns:
        styler = styler.map(highlight_drop, subset=["Price drop"])
    return styler


def _safe_int_range_slider(
    label: str,
    series: pd.Series,
    step: int = 1,
) -> tuple[int, int] | None:
    """Slider sigur pentru intervale întregi (evită eroarea Streamlit când min == max)."""
    clean = series.dropna()
    if clean.empty:
        return None
    min_val = int(clean.min())
    max_val = int(clean.max())
    if min_val == max_val:
        st.sidebar.caption(f"{label}: {min_val:,} (single value)".replace(",", "."))
        return (min_val, max_val)
    return st.sidebar.slider(label, min_value=min_val, max_value=max_val, value=(min_val, max_val), step=step)


def _seed_demo_database(db_path: Path) -> None:
    """Populează baza de date din `tests/sample_data/cars_sample.json` (ambele rulări)."""
    for snap in ("rulare_anterioara", "rulare_curenta"):
        collector = MockCollector(DEFAULT_SAMPLE_JSON, snapshot_key=snap, source_name=f"demo_{snap}")
        run_pipeline(
            collector=collector,
            db_path=db_path,
            save_report=False,
            emit_report=False,
        )


def render_dashboard() -> None:
    """Construiește și afișează interfața Streamlit."""
    st.set_page_config(
        page_title="Car Price Tracker",
        page_icon="🚗",
        layout="wide",
    )

    st.title("🚗 Car Price Tracker — Used Car Price Monitoring")

    st.sidebar.header("Filters")
    default_db = os.environ.get("CAR_TRACKER_DB_PATH", str(DEFAULT_DB_PATH))
    db_path_str = st.sidebar.text_input("SQLite Database", value=default_db)
    db_path = Path(db_path_str)

    all_df, histories_by_id = load_dashboard_data(db_path=db_path)

    if all_df.empty:
        st.warning(
            f"No active listings found in `{db_path}`. "
            "Run `python -m src.main --run-all-snapshots` or load the demo data below."
        )
        if DEFAULT_SAMPLE_JSON.exists() and st.button("Load 15 demo listings into cars.db"):
            _seed_demo_database(db_path)
            st.rerun()
        return

    # --- Filtre bară laterală ---
    all_brands = sorted(all_df["marca"].dropna().unique().tolist())
    selected_brands = st.sidebar.multiselect("Brand", options=all_brands, default=[])

    model_source = all_df.loc[all_df["marca"].isin(selected_brands)] if selected_brands else all_df
    available_models = sorted(model_source["model"].dropna().unique().tolist())
    selected_models = st.sidebar.multiselect("Model", options=available_models, default=[])

    selected_years = _safe_int_range_slider("Year range", all_df["an_fabricatie"], step=1)
    selected_km = _safe_int_range_slider("Mileage range (km)", all_df["km"], step=5000)

    all_fuels = sorted(all_df["combustibil"].dropna().unique().tolist())
    selected_fuels = st.sidebar.multiselect(
        "Fuel type", options=all_fuels, default=[], format_func=_display_fuel
    )

    all_transmissions = sorted(all_df["cutie_viteze"].dropna().unique().tolist())
    selected_transmissions = st.sidebar.multiselect(
        "Transmission", options=all_transmissions, default=[], format_func=_display_transmission
    )

    selected_prices = _safe_int_range_slider("Price range (EUR)", all_df["pret_eur"], step=500)

    all_sources = sorted(all_df["sursa"].dropna().unique().tolist())
    selected_sources = st.sidebar.multiselect("Source", options=all_sources, default=[])

    st.sidebar.divider()
    only_price_drops = st.sidebar.toggle("Price drops only", value=False)
    exclude_km_anomalies = st.sidebar.toggle("Exclude mileage anomalies", value=False)

    filtered_df = apply_filters(
        all_df,
        marci=selected_brands,
        modele=selected_models,
        an_range=selected_years,
        km_range=selected_km,
        combustibili=selected_fuels,
        cutii=selected_transmissions,
        pret_range=(float(selected_prices[0]), float(selected_prices[1])) if selected_prices else None,
        surse=selected_sources,
        only_price_drops=only_price_drops,
        exclude_km_anomalies=exclude_km_anomalies,
    )

    # --- 2. KPI-uri în partea de sus ---
    kpis = compute_kpis(filtered_df)
    kpi1, kpi2, kpi3, kpi4 = st.columns(4)
    kpi1.metric(
        "Active listings",
        f"{kpis['total_active']}",
        delta=f"of {len(all_df)} total" if len(filtered_df) != len(all_df) else "all active",
        delta_color="off",
    )
    kpi2.metric("Median price (current filter)", format_eur(kpis["median_price_eur"]))
    kpi3.metric("Average mileage", format_km(kpis["avg_km"]))
    kpi4.metric("Price drops (last 7 days)", f"{kpis['recent_price_drops_7d']}")

    if filtered_df.empty:
        st.info("No listings match the selected filters. Relax the filters in the sidebar.")
        return

    # --- 3. Tabel sortabil cu anunțurile ---
    st.subheader("Tracked listings")
    st.caption(
        "Click any column header to sort and select a row "
        "(or pick from the list below) for detailed analysis."
    )

    table_df = pd.DataFrame(
        {
            "Title": filtered_df["titlu"],
            "Brand": filtered_df["marca"],
            "Model": filtered_df["model"],
            "Year": filtered_df["an_fabricatie"],
            "Mileage": filtered_df["km"],
            "Price (EUR)": filtered_df["pret_eur"],
            "Price drop": filtered_df["scadere_label"],
            "Drop (%)": filtered_df["scadere_pct"].where(filtered_df["are_scadere_pret"], None),
            "vs. Median (%)": filtered_df["diferenta_fata_de_mediana_pct"],
            "Market median (EUR)": filtered_df["mediana_piata_eur"],
            "Fuel": filtered_df["combustibil"].map(_display_fuel),
            "Transmission": filtered_df["cutie_viteze"].map(_display_transmission),
            "City": filtered_df["oras"],
            "Source": filtered_df["sursa"],
            "Mileage signal": filtered_df["semnal_km"].map(_display_km_signal),
        }
    )

    table_event = st.dataframe(
        _style_table(table_df),
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        column_config={
            "Year": st.column_config.NumberColumn(format="%d"),
            "Mileage": st.column_config.NumberColumn(format="%,d km"),
            "Price (EUR)": st.column_config.NumberColumn(format="%,.0f €"),
            "Drop (%)": st.column_config.NumberColumn(format="-%.1f%%"),
            "vs. Median (%)": st.column_config.NumberColumn(format="%+.1f%%"),
            "Market median (EUR)": st.column_config.NumberColumn(format="%,.0f €"),
        },
    )

    # --- 4. Detaliu anunț selectat + grafice ---
    selected_rows = table_event.selection.rows if table_event and table_event.selection else []

    options_ids = filtered_df["listing_id"].tolist()
    labels_by_id = {
        int(row["listing_id"]): (
            f"{row['titlu']} — {format_eur(row['pret_eur'])} "
            f"({row['an_fabricatie']}, {format_km(row['km'])})"
        )
        for _, row in filtered_df.iterrows()
    }

    if selected_rows:
        selected_listing_id = int(filtered_df.iloc[selected_rows[0]]["listing_id"])
    else:
        selected_listing_id = st.selectbox(
            "Select a listing for detailed analysis (or click a row in the table):",
            options=options_ids,
            format_func=lambda lid: labels_by_id[lid],
        )

    selected_row = filtered_df.loc[filtered_df["listing_id"] == selected_listing_id].iloc[0]

    st.divider()
    st.subheader(f"Listing details: {selected_row['titlu']}")

    info_cols = st.columns(5)
    info_cols[0].metric("Current price", format_eur(selected_row["pret_eur"]))
    info_cols[1].metric(
        "Market median",
        format_eur(selected_row["mediana_piata_eur"]),
        delta=(
            f"{selected_row['diferenta_fata_de_mediana_pct']:+.1f}% vs. median"
            if pd.notna(selected_row["diferenta_fata_de_mediana_pct"])
            else None
        ),
        delta_color="inverse",
    )
    info_cols[2].metric("Mileage", format_km(selected_row["km"]))
    info_cols[3].metric(
        "Latest drop",
        selected_row["scadere_label"],
    )
    info_cols[4].metric("Comparables (±1 yr)", f"{int(selected_row['numar_comparabile'])}")

    if pd.notna(selected_row["anomalie_km"]):
        st.warning(f"Warning — mileage anomaly detected: {selected_row['motiv_anomalie']}")

    if selected_row["url"]:
        st.markdown(f"Listing URL: [{selected_row['url']}]({selected_row['url']})")

    chart_col1, chart_col2 = st.columns(2)

    with chart_col1:
        st.markdown("**Price history over time (`price_history`)**")
        history_df = build_price_history_df(histories_by_id.get(selected_listing_id, []))
        if history_df.empty:
            st.info("No price history available for this listing.")
        else:
            st.altair_chart(create_price_history_chart(history_df), width="stretch")
            if len(history_df) == 1:
                st.caption("Price has not changed yet (only 1 record in history).")

    with chart_col2:
        st.markdown(
            f"**Mileage vs. price — comparable cars ({selected_row['marca']} {selected_row['model']}, "
            f"year {selected_row['an_fabricatie']} ±1)**"
        )
        scatter_df, median_val = build_comparable_scatter_df(all_df, selected_listing_id, year_tolerance=1)
        if scatter_df.empty:
            st.info("Not enough comparable cars with valid mileage and price for comparison.")
        else:
            st.altair_chart(
                create_km_price_scatter_chart(scatter_df, median_price_eur=median_val),
                width="stretch",
            )
            st.caption(
                "The dashed green line indicates the market median. A red diamond in the bottom-left "
                "(below-median price + lower or normal mileage) signals a strong deal."
            )


if __name__ == "__main__":
    render_dashboard()

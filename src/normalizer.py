"""Curățare de date și calcul al prețului de referință al pieței pentru anunțuri auto SH.

Include funcții pentru normalizarea câmpurilor murdare (preț, km, an fabricație,
combustibil, cutie de viteze, marcă, model) și calculul medianei de preț pe
grupuri comparabile (marcă + model + an ±1), împreună cu ajustare și semnalare
în funcție de kilometraj.
"""

from __future__ import annotations

import re
import statistics
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Sequence

DEFAULT_EXCHANGE_RATES_TO_EUR: dict[str, float] = {
    "EUR": 1.0,
    "RON": 1.0 / 4.97,
    "USD": 0.92,
    "GBP": 1.17,
}

BRAND_ALIASES: dict[str, str] = {
    "vw": "Volkswagen",
    "v.w.": "Volkswagen",
    "volkswagen": "Volkswagen",
    "bmw": "BMW",
    "skoda": "Skoda",
    "mercedes": "Mercedes-Benz",
    "mercedes-benz": "Mercedes-Benz",
    "mercedes benz": "Mercedes-Benz",
    "mb": "Mercedes-Benz",
    "audi": "Audi",
    "dacia": "Dacia",
    "ford": "Ford",
    "renault": "Renault",
    "toyota": "Toyota",
    "hyundai": "Hyundai",
    "kia": "Kia",
    "opel": "Opel",
    "peugeot": "Peugeot",
    "volvo": "Volvo",
    "mazda": "Mazda",
    "honda": "Honda",
    "nissan": "Nissan",
    "seat": "Seat",
    "cupra": "Cupra",
    "suzuki": "Suzuki",
    "fiat": "Fiat",
    "citroen": "Citroen",
    "mitsubishi": "Mitsubishi",
    "subaru": "Subaru",
    "porsche": "Porsche",
    "land rover": "Land Rover",
    "alfa romeo": "Alfa Romeo",
    "mini": "MINI",
    "jeep": "Jeep",
    "tesla": "Tesla",
}

MODEL_ALIASES: dict[tuple[str | None, str], str] = {
    ("BMW", "3 series"): "Seria 3",
    ("BMW", "seria 3"): "Seria 3",
    ("BMW", "3er"): "Seria 3",
    ("BMW", "5 series"): "Seria 5",
    ("BMW", "seria 5"): "Seria 5",
    ("BMW", "1 series"): "Seria 1",
    ("BMW", "seria 1"): "Seria 1",
    ("Mercedes-Benz", "c class"): "Clasa C",
    ("Mercedes-Benz", "c-class"): "Clasa C",
    ("Mercedes-Benz", "clasa c"): "Clasa C",
    ("Mercedes-Benz", "e class"): "Clasa E",
    ("Mercedes-Benz", "e-class"): "Clasa E",
    ("Mercedes-Benz", "clasa e"): "Clasa E",
    ("Volkswagen", "golf 7"): "Golf",
    ("Volkswagen", "golf vii"): "Golf",
    ("Volkswagen", "golf 7.5"): "Golf",
    ("Volkswagen", "golf 8"): "Golf",
    ("Volkswagen", "golf viii"): "Golf",
    ("Skoda", "octavia 3"): "Octavia",
    ("Skoda", "octavia iii"): "Octavia",
    ("Skoda", "octavia 4"): "Octavia",
    ("Skoda", "octavia iv"): "Octavia",
}


def _strip_diacritics(text: str) -> str:
    """Elimină diacriticele și normalizează spațiile pentru potrivire robustă."""
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_text = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", ascii_text).strip().lower()


def clean_price(value: Any, default_currency: str = "EUR") -> tuple[float | None, str]:
    """Curăță un preț dintr-un string murdar și returnează `(suma, moneda)`.

    Exemple:
    - `"14.500 €"` -> `(14500.0, "EUR")`
    - `"14 500 EUR"` -> `(14500.0, "EUR")`
    - `"€ 25.900"` -> `(25900.0, "EUR")`
    - `"14.500,50 €"` -> `(14500.5, "EUR")`
    - `"72.000 RON"` -> `(72000.0, "RON")`
    - `"Negociabil"` / `None` -> `(None, "EUR")`
    """
    default_curr = default_currency.strip().upper()
    if value is None or isinstance(value, bool):
        return None, default_curr

    if isinstance(value, (int, float)):
        amount = round(float(value), 2)
        return (amount, default_curr) if amount > 0 else (None, default_curr)

    text = str(value).replace("\u00a0", " ").replace("\u202f", " ").strip()
    if not text:
        return None, default_curr

    lower = text.lower()
    currency = default_curr
    if "€" in text or re.search(r"\b(eur|euro)\b", lower):
        currency = "EUR"
    elif re.search(r"\b(ron|lei|leu)\b", lower):
        currency = "RON"
    elif "$" in text or re.search(r"\busd\b", lower):
        currency = "USD"
    elif "£" in text or re.search(r"\bgbp\b", lower):
        currency = "GBP"

    match = re.search(r"\d+(?:[ \t.,]\d+)*", text)
    if not match:
        return None, currency

    num_str = re.sub(r"[ \t]+", "", match.group(0))

    if "." in num_str and "," in num_str:
        # Ultimul separator întâlnit este separatorul zecimal.
        if num_str.rfind(",") > num_str.rfind("."):
            num_str = num_str.replace(".", "").replace(",", ".")
        else:
            num_str = num_str.replace(",", "")
    elif "," in num_str:
        if re.fullmatch(r"\d{1,3}(?:,\d{3})+", num_str):
            num_str = num_str.replace(",", "")
        else:
            num_str = num_str.replace(",", ".")
    elif "." in num_str:
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", num_str):
            num_str = num_str.replace(".", "")

    try:
        amount = round(float(num_str), 2)
    except ValueError:
        return None, currency

    return (amount, currency) if amount > 0 else (None, currency)


def convert_to_eur(
    amount: float | None,
    currency: str = "EUR",
    rates: dict[str, float] | None = None,
) -> float | None:
    """Convertește o sumă în EUR folosind cursurile furnizate (implicit rate statice locale)."""
    if amount is None:
        return None
    rate_map = rates or DEFAULT_EXCHANGE_RATES_TO_EUR
    curr = (currency or "EUR").strip().upper()
    rate = rate_map.get(curr, 1.0)
    return round(float(amount) * rate, 2)


def clean_km(value: Any) -> int | None:
    """Curăță kilometrajul dintr-un string murdar și returnează un întreg >= 0.

    Exemple:
    - `"145 000 km"` -> `145000`
    - `"145.000 KM"` -> `145000`
    - `"112k km"` / `"112 mii km"` -> `112000`
    - `"~182.500 km reali"` -> `182500`
    """
    if value is None or isinstance(value, bool):
        return None

    if isinstance(value, (int, float)):
        km_int = int(round(value))
        return km_int if km_int >= 0 else None

    text = str(value).replace("\u00a0", " ").replace("\u202f", " ").strip()
    if not text:
        return None

    if re.search(r"-\s*\d", text):
        return None

    # Formate abreviate: "112k km", "145.5k", "145 mii km"
    k_match = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:k\b|mii\b)", text, flags=re.IGNORECASE)
    if k_match:
        num = float(k_match.group(1).replace(",", "."))
        return int(round(num * 1000))

    match = re.search(r"\d+(?:[ \t.,]\d+)*", text)
    if not match:
        return None

    digits_only = re.sub(r"[ \t.,]", "", match.group(0))
    if not digits_only.isdigit():
        return None

    return int(digits_only)


def clean_year(value: Any, min_year: int = 1950, max_year: int | None = None) -> int | None:
    """Extrage și validează anul fabricației (4 cifre).

    Exemple:
    - `"2019"` -> `2019`
    - `"05/2019"` -> `2019`
    - `"An fabricație: 2018 (facelift)"` -> `2018`
    """
    if value is None or isinstance(value, bool):
        return None

    upper_bound = max_year if max_year is not None else datetime.now().year + 1

    if isinstance(value, (int, float)):
        year_int = int(value)
        return year_int if min_year <= year_int <= upper_bound else None

    text = str(value).strip()
    if not text:
        return None

    for candidate in re.findall(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)", text):
        year_int = int(candidate)
        if min_year <= year_int <= upper_bound:
            return year_int

    return None


def clean_fuel(value: Any) -> str | None:
    """Normalizează tipul de combustibil în categorii canonice.

    Categorii canonice: `"Diesel"`, `"Benzină"`, `"Hibrid"`, `"Benzină + GPL"`, `"Electric"`.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None

    norm = _strip_diacritics(text)

    is_hybrid = (
        any(tok in norm for tok in ("hibrid", "hybrid", "phev", "mhev", "plug-in", "plugin"))
        or ("electric" in norm and any(tok in norm for tok in ("benzina", "petrol", "diesel", "motorina")))
    )
    if is_hybrid:
        return "Hibrid"

    if any(tok in norm for tok in ("gpl", "lpg", "cng", "gaz")):
        return "Benzină + GPL"

    if re.search(r"\b(electric|electrica|ev|bev)\b", norm):
        return "Electric"

    if any(tok in norm for tok in ("diesel", "motorina", "tdi", "cdi", "dci", "hdi", "jtd", "crdi")):
        return "Diesel"

    if any(tok in norm for tok in ("benzina", "petrol", "gasoline", "tsi", "tfsi", "fsi", "mpi")):
        return "Benzină"

    return text


def clean_transmission(value: Any) -> str | None:
    """Normalizează cutia de viteze în `"Automată"` sau `"Manuală"`."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None

    norm = _strip_diacritics(text)

    auto_keywords = (
        "automata",
        "automatic",
        "automat",
        "dsg",
        "s-tronic",
        "stronic",
        "tiptronic",
        "steptronic",
        "multitronic",
        "e-cvt",
        "ecvt",
        "cvt",
        "dct",
        "edc",
        "powershift",
        "tronic",
        "8hp",
        "robotizata",
        "semi-automata",
        "a/t",
    )
    if any(tok in norm for tok in auto_keywords):
        return "Automată"

    manual_keywords = ("manuala", "manual", "m/t", "5+1", "6+1")
    if any(tok in norm for tok in manual_keywords):
        return "Manuală"

    return text


def clean_brand(value: Any) -> str | None:
    """Normalizează marca auto (ex: `"VW"` -> `"Volkswagen"`, `"Škoda"` -> `"Skoda"`)."""
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    if not text:
        return None

    norm = _strip_diacritics(text)
    if norm in BRAND_ALIASES:
        return BRAND_ALIASES[norm]

    return text.title()


def clean_model(value: Any, brand: str | None = None) -> str | None:
    """Normalizează modelul auto (ex: `"3 Series"` -> `"Seria 3"`, `"Golf VII"` -> `"Golf"`)."""
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    if not text:
        return None

    norm = _strip_diacritics(text)
    canonical_brand = clean_brand(brand) if brand else None

    if (canonical_brand, norm) in MODEL_ALIASES:
        return MODEL_ALIASES[(canonical_brand, norm)]

    # Verifică și potriviri după prefix (ex: "3 Series 320d" -> "Seria 3")
    for (alias_brand, alias_model), target_model in MODEL_ALIASES.items():
        if alias_brand == canonical_brand and (
            norm == alias_model or norm.startswith(alias_model + " ")
        ):
            return target_model

    return text


def normalize_listing(raw: dict[str, Any]) -> dict[str, Any]:
    """Curăță complet un dicționar brut de anunț auto pentru inserare în baza de date."""
    price_amount, detected_currency = clean_price(raw.get("pret"))
    explicit_currency = raw.get("moneda")
    currency = str(explicit_currency).strip().upper() if explicit_currency else detected_currency

    brand = clean_brand(raw.get("marca"))
    model = clean_model(raw.get("model"), brand=brand)

    oras_raw = raw.get("oras")
    oras = re.sub(r"\s+", " ", str(oras_raw)).strip() if oras_raw is not None and str(oras_raw).strip() else None

    titlu_raw = raw.get("titlu")
    titlu = re.sub(r"\s+", " ", str(titlu_raw)).strip() if titlu_raw is not None else ""

    normalized: dict[str, Any] = {
        "id_extern": str(raw["id_extern"]).strip(),
        "sursa": str(raw.get("sursa") or "necunoscut").strip().lower(),
        "titlu": titlu,
        "url": str(raw["url"]).strip() if raw.get("url") else None,
        "marca": brand,
        "model": model,
        "an_fabricatie": clean_year(raw.get("an_fabricatie")),
        "km": clean_km(raw.get("km")),
        "combustibil": clean_fuel(raw.get("combustibil")),
        "cutie_viteze": clean_transmission(raw.get("cutie_viteze")),
        "oras": oras,
        "pret": price_amount,
        "moneda": currency,
        "activ": bool(raw.get("activ", True)),
    }

    if "data_inregistrare" in raw and raw["data_inregistrare"] is not None:
        normalized["data_inregistrare"] = raw["data_inregistrare"]
    if "diferenta_fata_de_mediana_pct" in raw:
        normalized["diferenta_fata_de_mediana_pct"] = raw["diferenta_fata_de_mediana_pct"]

    return normalized


@dataclass(frozen=True)
class ReferencePriceResult:
    """Rezultatul calculului prețului de referință (mediană) și al scorului față de piață."""

    comparables_count: int
    median_price_eur: float | None
    median_km: float | None
    diferenta_fata_de_mediana_pct: float | None
    km_adjusted_reference_price_eur: float | None
    diferenta_ajustata_km_pct: float | None
    km_signal: str


def _listing_price_eur(listing: dict[str, Any]) -> float | None:
    pret = listing.get("pret")
    if pret is None:
        return None
    moneda = str(listing.get("moneda") or "EUR").upper()
    return convert_to_eur(float(pret), moneda)


def find_comparable_listings(
    target: dict[str, Any],
    listings: Sequence[dict[str, Any]],
    year_tolerance: int = 1,
    exclude_self: bool = False,
) -> list[dict[str, Any]]:
    """Returnează mașinile comparabile: aceeași marcă, același model și an fabricație ±year_tolerance."""
    target_brand = clean_brand(target.get("marca"))
    target_model = clean_model(target.get("model"), brand=target_brand)
    target_year = clean_year(target.get("an_fabricatie"))
    target_ext_id = target.get("id_extern")
    target_id = target.get("id")

    if not target_brand or not target_model or target_year is None:
        return []

    target_brand_key = _strip_diacritics(target_brand)
    target_model_key = _strip_diacritics(target_model)

    comparables: list[dict[str, Any]] = []
    for candidate in listings:
        if exclude_self:
            if target_ext_id is not None and candidate.get("id_extern") == target_ext_id:
                continue
            if target_id is not None and candidate.get("id") == target_id:
                continue

        cand_price = _listing_price_eur(candidate)
        if cand_price is None or cand_price <= 0:
            continue

        cand_brand = clean_brand(candidate.get("marca"))
        cand_model = clean_model(candidate.get("model"), brand=cand_brand)
        cand_year = clean_year(candidate.get("an_fabricatie"))
        if not cand_brand or not cand_model or cand_year is None:
            continue

        if (
            _strip_diacritics(cand_brand) == target_brand_key
            and _strip_diacritics(cand_model) == target_model_key
            and abs(cand_year - target_year) <= year_tolerance
        ):
            comparables.append(candidate)

    return comparables


def calculate_reference_price(
    target: dict[str, Any],
    listings: Sequence[dict[str, Any]],
    year_tolerance: int = 1,
    min_comparables: int = 2,
    km_adjustment_eur_per_10k: float = 350.0,
    max_km_adjustment_ratio: float = 0.30,
    exclude_self: bool = False,
) -> ReferencePriceResult:
    """Calculează mediana prețului pe mașini comparabile și diferența procentuală.

    - `diferenta_fata_de_mediana_pct`: negativă înseamnă sub mediana pieței (ofertă mai ieftină).
    - `diferenta_ajustata_km_pct`: ajustează prețul de referință în funcție de diferența de km
      față de mediana grupului (km mai mulți scad prețul corect; km mai puțini îl cresc),
      plafonat la ±`max_km_adjustment_ratio` din mediană.
    - `km_signal`: semnalizează dacă mașina are km mult peste/sub mediana grupului.
    """
    comparables = find_comparable_listings(
        target,
        listings,
        year_tolerance=year_tolerance,
        exclude_self=exclude_self,
    )
    target_price = _listing_price_eur(target)

    if len(comparables) < min_comparables or target_price is None:
        return ReferencePriceResult(
            comparables_count=len(comparables),
            median_price_eur=None,
            median_km=None,
            diferenta_fata_de_mediana_pct=None,
            km_adjusted_reference_price_eur=None,
            diferenta_ajustata_km_pct=None,
            km_signal="comparabile_insuficiente",
        )

    prices = [p for p in (_listing_price_eur(item) for item in comparables) if p is not None]
    median_price = round(float(statistics.median(prices)), 2)
    raw_diff_pct = round(((target_price - median_price) / median_price) * 100.0, 2)

    kms = [k for k in (clean_km(item.get("km")) for item in comparables) if k is not None]
    target_km = clean_km(target.get("km"))

    if target_km is None or not kms:
        return ReferencePriceResult(
            comparables_count=len(comparables),
            median_price_eur=median_price,
            median_km=round(float(statistics.median(kms)), 1) if kms else None,
            diferenta_fata_de_mediana_pct=raw_diff_pct,
            km_adjusted_reference_price_eur=median_price,
            diferenta_ajustata_km_pct=raw_diff_pct,
            km_signal="km_necunoscut",
        )

    median_km = round(float(statistics.median(kms)), 1)
    km_diff = target_km - median_km

    # Mașinile cu mai mulți km decât mediana au un preț corect mai mic (ajustare negativă).
    raw_adjustment = -(km_diff / 10_000.0) * km_adjustment_eur_per_10k
    max_adj = median_price * max_km_adjustment_ratio
    clamped_adjustment = max(-max_adj, min(max_adj, raw_adjustment))
    adjusted_ref_price = round(median_price + clamped_adjustment, 2)
    adjusted_diff_pct = round(((target_price - adjusted_ref_price) / adjusted_ref_price) * 100.0, 2)

    if median_km > 0 and (target_km > median_km * 1.35 or km_diff > 60_000):
        km_signal = "km_mult_peste_mediana"
    elif median_km > 0 and (target_km < median_km * 0.70 or km_diff < -40_000):
        km_signal = "km_sub_mediana"
    else:
        km_signal = "km_normali"

    return ReferencePriceResult(
        comparables_count=len(comparables),
        median_price_eur=median_price,
        median_km=median_km,
        diferenta_fata_de_mediana_pct=raw_diff_pct,
        km_adjusted_reference_price_eur=adjusted_ref_price,
        diferenta_ajustata_km_pct=adjusted_diff_pct,
        km_signal=km_signal,
    )


def compute_market_references(
    listings: Iterable[dict[str, Any]],
    year_tolerance: int = 1,
    min_comparables: int = 2,
    km_adjustment_eur_per_10k: float = 350.0,
) -> dict[str, ReferencePriceResult]:
    """Calculează scorurile de referință pentru un întreg lot de anunțuri, indexate după `id_extern`."""
    listing_list = list(listings)
    results: dict[str, ReferencePriceResult] = {}
    for item in listing_list:
        ext_id = str(item["id_extern"])
        results[ext_id] = calculate_reference_price(
            target=item,
            listings=listing_list,
            year_tolerance=year_tolerance,
            min_comparables=min_comparables,
            km_adjustment_eur_per_10k=km_adjustment_eur_per_10k,
        )
    return results

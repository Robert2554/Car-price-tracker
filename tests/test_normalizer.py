"""Teste unitare pentru curățarea datelor și calculul medianei din `src.normalizer`."""

import pytest

from src.normalizer import (
    calculate_reference_price,
    clean_brand,
    clean_fuel,
    clean_km,
    clean_model,
    clean_price,
    clean_transmission,
    clean_year,
    find_comparable_listings,
    normalize_listing,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("14.500 €", (14500.0, "EUR")),
        ("14 500 EUR", (14500.0, "EUR")),
        ("14,500 €", (14500.0, "EUR")),
        ("€ 25.900", (25900.0, "EUR")),
        ("14.500,50 €", (14500.5, "EUR")),
        ("14,500.50 EUR", (14500.5, "EUR")),
        ("11.900 € (negociabil)", (11900.0, "EUR")),
        ("72.500 RON", (72500.0, "RON")),
        ("72 500 lei", (72500.0, "RON")),
        (16200, (16200.0, "EUR")),
        ("Negociabil", (None, "EUR")),
        ("", (None, "EUR")),
        (None, (None, "EUR")),
    ],
)
def test_clean_price(raw, expected):
    assert clean_price(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("145 000 km", 145000),
        ("145.000 KM", 145000),
        ("118,000 km", 118000),
        ("112k km", 112000),
        ("112 mii km", 112000),
        ("145,5k", 145500),
        ("~182.500 km reali", 182500),
        ("0 km", 0),
        (135000, 135000),
        ("-5000 km", None),
        ("", None),
        (None, None),
    ],
)
def test_clean_km(raw, expected):
    assert clean_km(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2019", 2019),
        (2020, 2020),
        ("05/2019", 2019),
        ("11.2018", 2018),
        ("An fabricatie: 2021 (facelift)", 2021),
        ("1899", None),
        ("necunoscut", None),
        (None, None),
    ],
)
def test_clean_year(raw, expected):
    assert clean_year(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Diesel / Motorină", "Diesel"),
        ("Motorina", "Diesel"),
        ("2.0 TDI", "Diesel"),
        ("Benzină", "Benzină"),
        ("Benzina 1.5 TSI", "Benzină"),
        ("Benzină + Electric (Hybrid)", "Hibrid"),
        ("Plug-in Hybrid", "Hibrid"),
        ("Benzină + GPL", "Benzină + GPL"),
        ("Electrică", "Electric"),
        (None, None),
    ],
)
def test_clean_fuel(raw, expected):
    assert clean_fuel(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Automată / DSG", "Automată"),
        ("DSG", "Automată"),
        ("Automată Steptronic", "Automată"),
        ("Automată 8HP", "Automată"),
        ("Automatic", "Automată"),
        ("Manuală 6+1", "Manuală"),
        ("Manuala", "Manuală"),
        (None, None),
    ],
)
def test_clean_transmission(raw, expected):
    assert clean_transmission(raw) == expected


def test_brand_and_model_canonicalization():
    assert clean_brand("VW") == "Volkswagen"
    assert clean_brand("Škoda") == "Skoda"
    assert clean_brand("bmw") == "BMW"
    assert clean_model("3 Series", brand="bmw") == "Seria 3"
    assert clean_model("Golf VII", brand="VW") == "Golf"
    assert clean_model("Octavia 3", brand="Škoda") == "Octavia"


def test_normalize_listing_full():
    raw = {
        "id_extern": "av-001",
        "sursa": "Autovit",
        "titlu": "  VW Golf 7.5   2.0 TDI  ",
        "url": "https://example.local/av-001",
        "marca": "VW",
        "model": "Golf 7.5",
        "an_fabricatie": "05/2019",
        "km": "145 000 km",
        "combustibil": "Diesel / Motorină",
        "cutie_viteze": "Automată / DSG",
        "oras": "  București ",
        "pret": "14.500 €",
    }
    clean = normalize_listing(raw)
    assert clean["id_extern"] == "av-001"
    assert clean["sursa"] == "autovit"
    assert clean["titlu"] == "VW Golf 7.5 2.0 TDI"
    assert clean["marca"] == "Volkswagen"
    assert clean["model"] == "Golf"
    assert clean["an_fabricatie"] == 2019
    assert clean["km"] == 145000
    assert clean["combustibil"] == "Diesel"
    assert clean["cutie_viteze"] == "Automată"
    assert clean["oras"] == "București"
    assert clean["pret"] == 14500.0
    assert clean["moneda"] == "EUR"


def test_comparable_grouping_respects_year_tolerance():
    listings = [
        {"id_extern": "g1", "marca": "Volkswagen", "model": "Golf", "an_fabricatie": 2019, "pret": 14000, "km": 140000},
        {"id_extern": "g2", "marca": "VW", "model": "Golf VII", "an_fabricatie": 2018, "pret": 15000, "km": 150000},
        {"id_extern": "g3", "marca": "Volkswagen", "model": "Golf", "an_fabricatie": 2020, "pret": 16000, "km": 120000},
        {"id_extern": "g4", "marca": "Volkswagen", "model": "Golf", "an_fabricatie": 2016, "pret": 10000, "km": 210000},
        {"id_extern": "o1", "marca": "Skoda", "model": "Octavia", "an_fabricatie": 2019, "pret": 15500, "km": 145000},
    ]

    comparables = find_comparable_listings(listings[0], listings, year_tolerance=1)
    comparable_ids = {item["id_extern"] for item in comparables}
    assert comparable_ids == {"g1", "g2", "g3"}


def test_calculate_reference_price_median_and_km_adjustment():
    listings = [
        {"id_extern": "c1", "marca": "Volkswagen", "model": "Golf", "an_fabricatie": 2019, "pret": 13500, "km": 140000},
        {"id_extern": "c2", "marca": "Volkswagen", "model": "Golf", "an_fabricatie": 2019, "pret": 15000, "km": 145000},
        {"id_extern": "c3", "marca": "Volkswagen", "model": "Golf", "an_fabricatie": 2020, "pret": 16500, "km": 130000},
        {"id_extern": "c4", "marca": "Volkswagen", "model": "Golf", "an_fabricatie": 2018, "pret": 15000, "km": 150000},
        {"id_extern": "c5", "marca": "Volkswagen", "model": "Golf", "an_fabricatie": 2019, "pret": 12000, "km": 320000},
    ]

    # Mediana prețurilor [12000, 13500, 15000, 15000, 16500] = 15000
    # Mediana km [130000, 140000, 145000, 150000, 320000] = 145000
    deal_ref = calculate_reference_price(listings[0], listings)
    assert deal_ref.comparables_count == 5
    assert deal_ref.median_price_eur == 15000.0
    assert deal_ref.diferenta_fata_de_mediana_pct == -10.0
    assert deal_ref.km_signal == "km_normali"

    # Mașina c5 pare cu -20% sub mediană, dar are 320.000 km -> semnal km + preț ajustat mai mic
    high_km_ref = calculate_reference_price(listings[4], listings)
    assert high_km_ref.diferenta_fata_de_mediana_pct == -20.0
    assert high_km_ref.km_signal == "km_mult_peste_mediana"
    assert high_km_ref.km_adjusted_reference_price_eur < high_km_ref.median_price_eur
    assert high_km_ref.diferenta_ajustata_km_pct > high_km_ref.diferenta_fata_de_mediana_pct

"""Teste unitare pentru baza de date SQLite și deduplicarea istoricului de prețuri."""

from src.database import Database
from src.normalizer import normalize_listing


def _sample_listing(id_extern: str = "av-100", pret: str = "14.500 €", km: str = "145 000 km") -> dict:
    return normalize_listing(
        {
            "id_extern": id_extern,
            "sursa": "autovit",
            "titlu": "VW Golf 7.5 2.0 TDI",
            "url": f"https://example.local/{id_extern}",
            "marca": "VW",
            "model": "Golf 7.5",
            "an_fabricatie": "2019",
            "km": km,
            "combustibil": "Diesel / Motorină",
            "cutie_viteze": "Automată / DSG",
            "oras": "București",
            "pret": pret,
        }
    )


def test_schema_tables_created(tmp_path):
    db_file = tmp_path / "cars.db"
    with Database(db_file) as db:
        tables = {
            row["name"]
            for row in db.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert {"listings", "price_history"}.issubset(tables)


def test_deduplication_does_not_duplicate_unchanged_price(tmp_path):
    db_file = tmp_path / "cars.db"
    with Database(db_file) as db:
        first = db.upsert_listing(_sample_listing(pret="14.500 €"), timestamp="2026-12-10T10:00:00+00:00")
        assert first.is_new is True
        assert first.price_changed is True

        # Același anunț, același preț scris în alt format text murdar ("14 500 EUR")
        second = db.upsert_listing(_sample_listing(pret="14 500 EUR"), timestamp="2026-12-15T10:00:00+00:00")
        assert second.is_new is False
        assert second.price_changed is False
        assert second.listing_id == first.listing_id

        # Există un singur anunț și un singur rând în price_history
        all_listings = db.get_all_listings()
        assert len(all_listings) == 1
        assert all_listings[0]["data_prima_aparitie"] == "2026-12-10T10:00:00+00:00"
        assert all_listings[0]["ultima_verificare"] == "2026-12-15T10:00:00+00:00"

        history = db.get_price_history(first.listing_id)
        assert len(history) == 1
        assert history[0]["pret"] == 14500.0


def test_price_history_inserts_only_on_price_change(tmp_path):
    db_file = tmp_path / "cars.db"
    with Database(db_file) as db:
        r1 = db.upsert_listing(_sample_listing(pret="15.000 €"), timestamp="2026-12-01T10:00:00+00:00")
        r2 = db.upsert_listing(_sample_listing(pret="15.000 €"), timestamp="2026-12-05T10:00:00+00:00")
        r3 = db.upsert_listing(_sample_listing(pret="14.200 €"), timestamp="2026-12-10T10:00:00+00:00")
        r4 = db.upsert_listing(_sample_listing(pret="14 200 EUR"), timestamp="2026-12-12T10:00:00+00:00")
        r5 = db.upsert_listing(_sample_listing(pret="13.800 €"), timestamp="2026-12-20T10:00:00+00:00")

        assert (r1.price_changed, r2.price_changed, r3.price_changed, r4.price_changed, r5.price_changed) == (
            True,
            False,
            True,
            False,
            True,
        )

        history = db.get_price_history(r1.listing_id)
        assert [row["pret"] for row in history] == [15000.0, 14200.0, 13800.0]


def test_mark_inactive_not_in(tmp_path):
    db_file = tmp_path / "cars.db"
    with Database(db_file) as db:
        db.upsert_listing(_sample_listing(id_extern="av-1"), timestamp="2026-12-10T10:00:00+00:00")
        db.upsert_listing(_sample_listing(id_extern="av-2"), timestamp="2026-12-10T10:00:00+00:00")

        deactivated = db.mark_inactive_not_in("autovit", active_external_ids=["av-1"])
        assert deactivated == 1

        active = db.get_all_listings(active_only=True)
        assert [row["id_extern"] for row in active] == ["av-1"]

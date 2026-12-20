"""Strat de persistență SQLite pentru car-price-tracker.

Gestionează tabelele `listings` și `price_history` și asigură deduplicarea
istoricului de prețuri: un rând nou în `price_history` este inserat doar la
apariția unui anunț nou sau când prețul (ori moneda) acestuia se modifică.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

DEFAULT_DB_PATH = Path("cars.db")


def utc_now_iso() -> str:
    """Returnează timestamp-ul curent în format ISO-8601 (fără microsecunde)."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass(frozen=True)
class UpsertResult:
    """Rezultatul inserării sau actualizării unui anunț."""

    listing_id: int
    id_extern: str
    is_new: bool
    price_changed: bool
    previous_price: float | None
    new_price: float | None
    price_history_id: int | None


class Database:
    """Wrapper peste SQLite pentru stocarea anunțurilor și a istoricului de prețuri."""

    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self.init_db()

    @property
    def connection(self) -> sqlite3.Connection:
        return self._conn

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def close(self) -> None:
        """Închide conexiunea SQLite."""
        self._conn.close()

    def init_db(self) -> None:
        """Creează tabelele `listings` și `price_history` împreună cu indecșii necesari."""
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS listings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    id_extern TEXT NOT NULL UNIQUE,
                    sursa TEXT NOT NULL,
                    titlu TEXT NOT NULL,
                    url TEXT,
                    marca TEXT,
                    model TEXT,
                    an_fabricatie INTEGER,
                    km INTEGER,
                    combustibil TEXT,
                    cutie_viteze TEXT,
                    oras TEXT,
                    data_prima_aparitie TEXT NOT NULL,
                    ultima_verificare TEXT NOT NULL,
                    activ INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS price_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    listing_id INTEGER NOT NULL,
                    pret REAL NOT NULL,
                    moneda TEXT NOT NULL DEFAULT 'EUR',
                    diferenta_fata_de_mediana_pct REAL,
                    data_inregistrare TEXT NOT NULL,
                    FOREIGN KEY (listing_id) REFERENCES listings(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_listings_comparable
                    ON listings (marca, model, an_fabricatie);

                CREATE INDEX IF NOT EXISTS idx_listings_activ
                    ON listings (activ);

                CREATE INDEX IF NOT EXISTS idx_price_history_listing_time
                    ON price_history (listing_id, data_inregistrare, id);
                """
            )

    def _get_latest_price_row(self, listing_id: int) -> sqlite3.Row | None:
        cursor = self._conn.execute(
            """
            SELECT id, listing_id, pret, moneda, diferenta_fata_de_mediana_pct, data_inregistrare
            FROM price_history
            WHERE listing_id = ?
            ORDER BY data_inregistrare DESC, id DESC
            LIMIT 1
            """,
            (listing_id,),
        )
        return cursor.fetchone()

    def upsert_listing(
        self,
        listing: dict[str, Any],
        timestamp: str | None = None,
    ) -> UpsertResult:
        """Inserează un anunț nou sau actualizează unul existent.

        Regulă de deduplicare pentru `price_history`:
        - Dacă anunțul este nou și are preț valid, se inserează primul rând în `price_history`.
        - Dacă anunțul există deja și prețul (și moneda) NU s-au schimbat, NU se adaugă un rând nou.
        - Dacă prețul (sau moneda) s-a modificat, se inserează un rând nou în `price_history`.
        """
        id_extern = str(listing["id_extern"]).strip()
        if not id_extern:
            raise ValueError("Câmpul 'id_extern' nu poate fi gol.")

        now = timestamp or listing.get("data_inregistrare") or utc_now_iso()
        sursa = str(listing.get("sursa") or "necunoscut").strip()
        titlu = str(listing.get("titlu") or "").strip()
        url = listing.get("url")
        marca = listing.get("marca")
        model = listing.get("model")
        an_fabricatie = listing.get("an_fabricatie")
        km = listing.get("km")
        combustibil = listing.get("combustibil")
        cutie_viteze = listing.get("cutie_viteze")
        oras = listing.get("oras")
        activ = 1 if listing.get("activ", True) else 0

        raw_price = listing.get("pret")
        new_price = round(float(raw_price), 2) if raw_price is not None else None
        moneda = str(listing.get("moneda") or "EUR").strip().upper()
        diff_pct = listing.get("diferenta_fata_de_mediana_pct")

        with self._conn:
            existing = self._conn.execute(
                "SELECT id FROM listings WHERE id_extern = ?",
                (id_extern,),
            ).fetchone()

            if existing is None:
                cursor = self._conn.execute(
                    """
                    INSERT INTO listings (
                        id_extern, sursa, titlu, url, marca, model,
                        an_fabricatie, km, combustibil, cutie_viteze, oras,
                        data_prima_aparitie, ultima_verificare, activ
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        id_extern,
                        sursa,
                        titlu,
                        url,
                        marca,
                        model,
                        an_fabricatie,
                        km,
                        combustibil,
                        cutie_viteze,
                        oras,
                        now,
                        now,
                        activ,
                    ),
                )
                listing_id = int(cursor.lastrowid)
                price_history_id: int | None = None
                price_changed = False

                if new_price is not None:
                    ph_cursor = self._conn.execute(
                        """
                        INSERT INTO price_history (
                            listing_id, pret, moneda, diferenta_fata_de_mediana_pct, data_inregistrare
                        )
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (listing_id, new_price, moneda, diff_pct, now),
                    )
                    price_history_id = int(ph_cursor.lastrowid)
                    price_changed = True

                return UpsertResult(
                    listing_id=listing_id,
                    id_extern=id_extern,
                    is_new=True,
                    price_changed=price_changed,
                    previous_price=None,
                    new_price=new_price,
                    price_history_id=price_history_id,
                )

            listing_id = int(existing["id"])
            self._conn.execute(
                """
                UPDATE listings
                SET sursa = ?,
                    titlu = ?,
                    url = COALESCE(?, url),
                    marca = COALESCE(?, marca),
                    model = COALESCE(?, model),
                    an_fabricatie = COALESCE(?, an_fabricatie),
                    km = COALESCE(?, km),
                    combustibil = COALESCE(?, combustibil),
                    cutie_viteze = COALESCE(?, cutie_viteze),
                    oras = COALESCE(?, oras),
                    ultima_verificare = ?,
                    activ = ?
                WHERE id = ?
                """,
                (
                    sursa,
                    titlu,
                    url,
                    marca,
                    model,
                    an_fabricatie,
                    km,
                    combustibil,
                    cutie_viteze,
                    oras,
                    now,
                    activ,
                    listing_id,
                ),
            )

            latest = self._get_latest_price_row(listing_id)
            previous_price = round(float(latest["pret"]), 2) if latest is not None else None
            previous_currency = str(latest["moneda"]).upper() if latest is not None else None

            if new_price is None:
                return UpsertResult(
                    listing_id=listing_id,
                    id_extern=id_extern,
                    is_new=False,
                    price_changed=False,
                    previous_price=previous_price,
                    new_price=previous_price,
                    price_history_id=int(latest["id"]) if latest is not None else None,
                )

            same_price = (
                latest is not None
                and previous_price == new_price
                and previous_currency == moneda
            )
            if same_price:
                if diff_pct is not None and latest["diferenta_fata_de_mediana_pct"] != diff_pct:
                    self._conn.execute(
                        "UPDATE price_history SET diferenta_fata_de_mediana_pct = ? WHERE id = ?",
                        (diff_pct, int(latest["id"])),
                    )
                return UpsertResult(
                    listing_id=listing_id,
                    id_extern=id_extern,
                    is_new=False,
                    price_changed=False,
                    previous_price=previous_price,
                    new_price=new_price,
                    price_history_id=int(latest["id"]),
                )

            ph_cursor = self._conn.execute(
                """
                INSERT INTO price_history (
                    listing_id, pret, moneda, diferenta_fata_de_mediana_pct, data_inregistrare
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (listing_id, new_price, moneda, diff_pct, now),
            )
            return UpsertResult(
                listing_id=listing_id,
                id_extern=id_extern,
                is_new=False,
                price_changed=True,
                previous_price=previous_price,
                new_price=new_price,
                price_history_id=int(ph_cursor.lastrowid),
            )

    def upsert_many(
        self,
        listings: Iterable[dict[str, Any]],
        timestamp: str | None = None,
    ) -> list[UpsertResult]:
        """Inserează/actualizează un lot de anunțuri și returnează lista de rezultate."""
        return [self.upsert_listing(item, timestamp=timestamp) for item in listings]

    def get_listing_by_external_id(self, id_extern: str) -> dict[str, Any] | None:
        """Returnează un anunț după `id_extern` sau `None` dacă nu există."""
        row = self._conn.execute(
            "SELECT * FROM listings WHERE id_extern = ?",
            (id_extern,),
        ).fetchone()
        return dict(row) if row is not None else None

    def get_all_listings(self, active_only: bool = True) -> list[dict[str, Any]]:
        """Returnează toate anunțurile (implicit doar cele active)."""
        query = "SELECT * FROM listings"
        if active_only:
            query += " WHERE activ = 1"
        query += " ORDER BY id ASC"
        return [dict(row) for row in self._conn.execute(query).fetchall()]

    def get_price_history(self, listing_id: int) -> list[dict[str, Any]]:
        """Returnează istoricul complet de prețuri al unui anunț, ordonat cronologic."""
        rows = self._conn.execute(
            """
            SELECT id, listing_id, pret, moneda, diferenta_fata_de_mediana_pct, data_inregistrare
            FROM price_history
            WHERE listing_id = ?
            ORDER BY data_inregistrare ASC, id ASC
            """,
            (listing_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def get_listings_with_latest_price(self, active_only: bool = True) -> list[dict[str, Any]]:
        """Returnează anunțurile împreună cu ultima înregistrare de preț din `price_history`."""
        where_clause = "WHERE l.activ = 1" if active_only else ""
        rows = self._conn.execute(
            f"""
            SELECT
                l.*,
                ph.id AS price_history_id,
                ph.pret AS pret,
                ph.moneda AS moneda,
                ph.diferenta_fata_de_mediana_pct AS diferenta_fata_de_mediana_pct,
                ph.data_inregistrare AS data_ultimului_pret
            FROM listings l
            LEFT JOIN price_history ph
                ON ph.id = (
                    SELECT ph2.id
                    FROM price_history ph2
                    WHERE ph2.listing_id = l.id
                    ORDER BY ph2.data_inregistrare DESC, ph2.id DESC
                    LIMIT 1
                )
            {where_clause}
            ORDER BY l.id ASC
            """
        ).fetchall()
        return [dict(row) for row in rows]

    def update_median_diff(self, price_history_id: int, diff_pct: float | None) -> None:
        """Actualizează câmpul `diferenta_fata_de_mediana_pct` pentru o înregistrare de preț."""
        with self._conn:
            self._conn.execute(
                "UPDATE price_history SET diferenta_fata_de_mediana_pct = ? WHERE id = ?",
                (diff_pct, price_history_id),
            )

    def mark_inactive_not_in(self, sursa: str, active_external_ids: Iterable[str]) -> int:
        """Marchează drept inactive (`activ = 0`) anunțurile dintr-o sursă care nu mai apar."""
        active_set = {str(x).strip() for x in active_external_ids if str(x).strip()}
        with self._conn:
            if not active_set:
                cursor = self._conn.execute(
                    "UPDATE listings SET activ = 0 WHERE sursa = ? AND activ = 1",
                    (sursa,),
                )
                return cursor.rowcount

            placeholders = ",".join("?" for _ in active_set)
            cursor = self._conn.execute(
                f"""
                UPDATE listings
                SET activ = 0
                WHERE sursa = ? AND activ = 1 AND id_extern NOT IN ({placeholders})
                """,
                (sursa, *active_set),
            )
            return cursor.rowcount

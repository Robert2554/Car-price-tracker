"""Colectori de anunțuri auto pentru car-price-tracker.

Definește:
- `BaseCollector`: interfață abstractă pentru orice sursă de anunțuri;
- `MockCollector`: citește anunțuri dintr-un fișier JSON local (testare offline);
- `HtmlCollector`: schelet de colector HTML (`requests` + `BeautifulSoup`) cu
  timeout explicit, retry cu exponential backoff, User-Agent, rate limiting și
  verificare opțională `robots.txt`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup, Tag

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = (
    "CarPriceTracker/0.1 (+https://local.car-price-tracker; personal-use; Python-requests)"
)
RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})


class CollectorError(RuntimeError):
    """Eroare ridicată de un colector la preluarea sau parsarea datelor."""


class BaseCollector(ABC):
    """Interfață de bază pentru sursele de anunțuri auto."""

    def __init__(self, source_name: str) -> None:
        cleaned = source_name.strip().lower()
        if not cleaned:
            raise ValueError("Numele sursei ('source_name') nu poate fi gol.")
        self.source_name = cleaned
        self.snapshot_timestamp: str | None = None

    @abstractmethod
    def collect(self) -> list[dict[str, Any]]:
        """Colectează și returnează lista brută de anunțuri (dicționare)."""


class MockCollector(BaseCollector):
    """Colector offline care citește anunțuri dintr-un fișier JSON local.

    Suportă următoarele structuri JSON:
    1. Listă directă de anunțuri: `[{...}, {...}]`
    2. Dicționar cu cheie `anunturi` (și opțional `timestamp`):
       `{"timestamp": "...", "anunturi": [...]}`
    3. Fișier cu mai multe rulări (ca `tests/sample_data/cars_sample.json`),
       selectabile prin `snapshot_key` (ex: `"rulare_anterioara"`, `"rulare_curenta"`).
    """

    def __init__(
        self,
        json_path: str | Path,
        snapshot_key: str | None = None,
        source_name: str = "mock",
    ) -> None:
        super().__init__(source_name=source_name)
        self.json_path = Path(json_path)
        self.snapshot_key = snapshot_key

    def collect(self) -> list[dict[str, Any]]:
        if not self.json_path.exists():
            raise CollectorError(f"Fișierul JSON pentru MockCollector nu există: {self.json_path}")

        logger.info(
            "Pornire colectare offline din JSON",
            extra={
                "fields": {
                    "collector": "MockCollector",
                    "path": str(self.json_path),
                    "snapshot_key": self.snapshot_key or "auto",
                }
            },
        )

        try:
            payload = json.loads(self.json_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CollectorError(f"Nu s-a putut citi JSON-ul {self.json_path}: {exc}") from exc

        listings: list[dict[str, Any]]
        self.snapshot_timestamp = None

        if isinstance(payload, list):
            listings = payload
        elif isinstance(payload, dict):
            if self.snapshot_key:
                if self.snapshot_key not in payload:
                    raise CollectorError(
                        f"Cheia de snapshot '{self.snapshot_key}' nu există în {self.json_path}."
                    )
                section = payload[self.snapshot_key]
                listings, self.snapshot_timestamp = self._extract_section(section)
            elif "anunturi" in payload:
                listings, self.snapshot_timestamp = self._extract_section(payload)
            elif "rulare_curenta" in payload:
                listings, self.snapshot_timestamp = self._extract_section(payload["rulare_curenta"])
            else:
                raise CollectorError(
                    f"Structură JSON nerecunoscută în {self.json_path}. "
                    "Aștept listă, cheie 'anunturi' sau un 'snapshot_key' explicit."
                )
        else:
            raise CollectorError(f"Format JSON invalid în {self.json_path}.")

        logger.info(
            "Colectare offline finalizată",
            extra={
                "fields": {
                    "collector": "MockCollector",
                    "listings_count": len(listings),
                    "snapshot_timestamp": self.snapshot_timestamp,
                }
            },
        )
        return listings

    @staticmethod
    def _extract_section(section: Any) -> tuple[list[dict[str, Any]], str | None]:
        if isinstance(section, list):
            return section, None
        if isinstance(section, dict) and isinstance(section.get("anunturi"), list):
            ts = section.get("timestamp")
            return section["anunturi"], str(ts) if ts is not None else None
        raise CollectorError("Secțiunea JSON selectată nu conține o listă validă 'anunturi'.")


@dataclass(frozen=True)
class HtmlSelectorConfig:
    """Configurație declarativă de selectori CSS pentru extragerea cardurilor de anunțuri."""

    card: str = "article.listing-card"
    title: str = "h2.listing-title"
    link: str = "a.listing-link"
    price: str = ".listing-price"
    km: str = ".listing-km"
    year: str = ".listing-year"
    fuel: str = ".listing-fuel"
    transmission: str = ".listing-transmission"
    city: str = ".listing-city"
    brand: str | None = ".listing-brand"
    model: str | None = ".listing-model"
    external_id_attr: str = "data-listing-id"


class HtmlCollector(BaseCollector):
    """Schelet de colector HTML bazat pe `requests` și `BeautifulSoup`.

    Mecanisme de reziliență și politețe incluse:
    - timeout explicit pe fiecare cerere HTTP;
    - retry cu exponential backoff (2–3 încercări) pentru erori de rețea, HTTP 429 și 5xx;
    - header `User-Agent` configurabil;
    - rate limit (pauză minimă între cereri succesive);
    - verificare opțională `robots.txt` per domeniu.
    """

    def __init__(
        self,
        source_name: str,
        urls: Sequence[str],
        selectors: HtmlSelectorConfig | None = None,
        timeout: float = 15.0,
        max_attempts: int = 3,
        backoff_base: float = 1.0,
        rate_limit_delay: float = 1.5,
        user_agent: str = DEFAULT_USER_AGENT,
        respect_robots_txt: bool = True,
        fail_fast: bool = False,
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(source_name=source_name)
        if max_attempts < 1:
            raise ValueError("'max_attempts' trebuie să fie >= 1.")
        if timeout <= 0:
            raise ValueError("'timeout' trebuie să fie > 0.")
        if rate_limit_delay < 0:
            raise ValueError("'rate_limit_delay' trebuie să fie >= 0.")

        self.urls = list(urls)
        self.selectors = selectors or HtmlSelectorConfig()
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.backoff_base = backoff_base
        self.rate_limit_delay = rate_limit_delay
        self.user_agent = user_agent
        self.respect_robots_txt = respect_robots_txt
        self.fail_fast = fail_fast

        self._sleep = sleep_fn
        self._monotonic = monotonic_fn
        self._last_request_ts: float | None = None
        self._robots_cache: dict[str, RobotFileParser | None] = {}

        self._owns_session = session is None
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "ro-RO,ro;q=0.9,en;q=0.8",
            }
        )

    def close(self) -> None:
        """Închide sesiunea HTTP dacă a fost creată intern."""
        if self._owns_session:
            self.session.close()

    def __enter__(self) -> "HtmlCollector":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def _apply_rate_limit(self) -> None:
        """Asigură o pauză minimă între două cereri HTTP consecutive."""
        if self.rate_limit_delay <= 0 or self._last_request_ts is None:
            return
        elapsed = self._monotonic() - self._last_request_ts
        remaining = self.rate_limit_delay - elapsed
        if remaining > 0:
            logger.debug(
                "Aplicare rate limit între cereri",
                extra={"fields": {"source": self.source_name, "sleep_seconds": round(remaining, 3)}},
            )
            self._sleep(remaining)

    def is_allowed_by_robots(self, url: str) -> bool:
        """Verifică `robots.txt` pentru URL-ul cerut (cu cache per domeniu)."""
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            return True

        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._robots_cache:
            robots_url = f"{origin}/robots.txt"
            parser = RobotFileParser()
            parser.set_url(robots_url)
            try:
                response = self.session.get(robots_url, timeout=min(self.timeout, 10.0))
                if response.status_code == 200:
                    parser.parse(response.text.splitlines())
                    self._robots_cache[origin] = parser
                elif response.status_code in (401, 403):
                    # Acces restricționat la robots.txt -> conservator, blocăm.
                    parser.parse(["User-agent: *", "Disallow: /"])
                    self._robots_cache[origin] = parser
                else:
                    # 404 sau indisponibil -> conform RFC 9309, nu există restricții explicite.
                    self._robots_cache[origin] = None
            except requests.RequestException as exc:
                logger.warning(
                    "Nu s-a putut descărca robots.txt; se continuă cu prudență",
                    extra={"fields": {"robots_url": robots_url, "error": str(exc)}},
                )
                self._robots_cache[origin] = None

        cached = self._robots_cache[origin]
        if cached is None:
            return True
        return cached.can_fetch(self.user_agent, url)

    def fetch_page(self, url: str) -> str:
        """Descarcă HTML-ul unei pagini cu rate limiting, timeout explicit și retry exponențial."""
        if self.respect_robots_txt and not self.is_allowed_by_robots(url):
            raise CollectorError(f"URL blocat de robots.txt pentru User-Agent-ul configurat: {url}")

        last_error: Exception | None = None

        for attempt in range(1, self.max_attempts + 1):
            self._apply_rate_limit()
            self._last_request_ts = self._monotonic()

            try:
                logger.debug(
                    "Trimitere cerere HTTP",
                    extra={
                        "fields": {
                            "source": self.source_name,
                            "url": url,
                            "attempt": attempt,
                            "max_attempts": self.max_attempts,
                            "timeout": self.timeout,
                        }
                    },
                )
                response = self.session.get(url, timeout=self.timeout)
                status = response.status_code

                if 200 <= status < 300:
                    return response.text

                if status in RETRYABLE_STATUS_CODES:
                    retry_after = self._parse_retry_after(response.headers.get("Retry-After"))
                    last_error = requests.HTTPError(
                        f"HTTP {status} pentru {url}", response=response
                    )
                    if attempt < self.max_attempts:
                        backoff = max(
                            self.backoff_base * (2 ** (attempt - 1)),
                            retry_after or 0.0,
                        )
                        logger.warning(
                            "Răspuns HTTP temporar; reîncercare cu exponential backoff",
                            extra={
                                "fields": {
                                    "source": self.source_name,
                                    "url": url,
                                    "status_code": status,
                                    "attempt": attempt,
                                    "backoff_seconds": round(backoff, 2),
                                }
                            },
                        )
                        self._sleep(backoff)
                        continue
                    break

                # Erori 4xx neretryable (ex: 404, 403, 400) -> nu insistăm pe site.
                raise CollectorError(f"Cerere eșuată definitiv cu HTTP {status} pentru {url}")

            except requests.RequestException as exc:
                last_error = exc
                if attempt < self.max_attempts:
                    backoff = self.backoff_base * (2 ** (attempt - 1))
                    logger.warning(
                        "Eroare de rețea; reîncercare cu exponential backoff",
                        extra={
                            "fields": {
                                "source": self.source_name,
                                "url": url,
                                "attempt": attempt,
                                "backoff_seconds": round(backoff, 2),
                                "error": str(exc),
                            }
                        },
                    )
                    self._sleep(backoff)
                    continue
                break

        raise CollectorError(
            f"Descărcarea {url} a eșuat după {self.max_attempts} încercări: {last_error}"
        ) from last_error

    @staticmethod
    def _parse_retry_after(header_value: str | None) -> float | None:
        if not header_value:
            return None
        try:
            seconds = float(header_value.strip())
            return seconds if seconds > 0 else None
        except ValueError:
            return None

    @staticmethod
    def _extract_text(card: Tag, selector: str | None) -> str | None:
        if not selector:
            return None
        node = card.select_one(selector)
        if node is None:
            return None
        text = node.get_text(" ", strip=True)
        return text if text else None

    def parse_listings(self, html: str, page_url: str) -> list[dict[str, Any]]:
        """Extrage anunțuri brute din HTML folosind `BeautifulSoup` și `self.selectors`.

        Pentru site-uri cu structură atipică, poți suprascrie această metodă într-o subclasă.
        """
        soup = BeautifulSoup(html, "html.parser")
        cards = soup.select(self.selectors.card)
        results: list[dict[str, Any]] = []

        for card in cards:
            title = self._extract_text(card, self.selectors.title) or ""
            price = self._extract_text(card, self.selectors.price)

            link_node = card.select_one(self.selectors.link)
            raw_href = link_node.get("href") if link_node is not None else None
            full_url = urljoin(page_url, str(raw_href)) if raw_href else page_url

            raw_ext_id = card.get(self.selectors.external_id_attr)
            if raw_ext_id:
                id_extern = str(raw_ext_id).strip()
            else:
                digest = hashlib.sha256(f"{self.source_name}|{full_url}|{title}".encode("utf-8")).hexdigest()[:16]
                id_extern = f"{self.source_name}-{digest}"

            results.append(
                {
                    "id_extern": id_extern,
                    "sursa": self.source_name,
                    "titlu": title,
                    "url": full_url,
                    "marca": self._extract_text(card, self.selectors.brand),
                    "model": self._extract_text(card, self.selectors.model),
                    "an_fabricatie": self._extract_text(card, self.selectors.year),
                    "km": self._extract_text(card, self.selectors.km),
                    "combustibil": self._extract_text(card, self.selectors.fuel),
                    "cutie_viteze": self._extract_text(card, self.selectors.transmission),
                    "oras": self._extract_text(card, self.selectors.city),
                    "pret": price,
                }
            )

        return results

    def collect(self) -> list[dict[str, Any]]:
        """Parcurge toate URL-urile configurate, descarcă și parsează anunțurile."""
        all_listings: list[dict[str, Any]] = []
        logger.info(
            "Pornire colectare HTML",
            extra={
                "fields": {
                    "collector": "HtmlCollector",
                    "source": self.source_name,
                    "pages_count": len(self.urls),
                }
            },
        )

        for url in self.urls:
            try:
                html = self.fetch_page(url)
                page_listings = self.parse_listings(html, page_url=url)
                all_listings.extend(page_listings)
                logger.info(
                    "Pagină HTML procesată",
                    extra={
                        "fields": {
                            "source": self.source_name,
                            "url": url,
                            "extracted_count": len(page_listings),
                        }
                    },
                )
            except CollectorError as exc:
                logger.error(
                    "Eroare la colectarea paginii HTML",
                    extra={"fields": {"source": self.source_name, "url": url, "error": str(exc)}},
                )
                if self.fail_fast:
                    raise

        logger.info(
            "Colectare HTML finalizată",
            extra={
                "fields": {
                    "collector": "HtmlCollector",
                    "source": self.source_name,
                    "total_listings": len(all_listings),
                }
            },
        )
        return all_listings

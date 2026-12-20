"""Teste unitare pentru `BaseCollector`, `MockCollector` și `HtmlCollector`."""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

from src.collector import (
    DEFAULT_USER_AGENT,
    BaseCollector,
    CollectorError,
    HtmlCollector,
    HtmlSelectorConfig,
    MockCollector,
)

SAMPLE_DATA_PATH = Path(__file__).parent / "sample_data" / "cars_sample.json"

SAMPLE_HTML_PAGE = """
<!doctype html>
<html lang="ro">
<body>
  <article class="listing-card" data-listing-id="ext-901">
    <h2 class="listing-title">VW Golf 7.5 2.0 TDI Highline</h2>
    <a class="listing-link" href="/anunt/vw-golf-901">Detalii</a>
    <span class="listing-brand">VW</span>
    <span class="listing-model">Golf 7.5</span>
    <span class="listing-price">14.500 €</span>
    <span class="listing-km">145 000 km</span>
    <span class="listing-year">2019</span>
    <span class="listing-fuel">Diesel / Motorină</span>
    <span class="listing-transmission">Automată / DSG</span>
    <span class="listing-city">București</span>
  </article>
  <article class="listing-card">
    <h2 class="listing-title">Skoda Octavia 2.0 TDI</h2>
    <a class="listing-link" href="https://cars.example/anunt/oct-902">Detalii</a>
    <span class="listing-brand">Skoda</span>
    <span class="listing-model">Octavia</span>
    <span class="listing-price">15 900 EUR</span>
    <span class="listing-km">130.000 km</span>
    <span class="listing-year">2020</span>
    <span class="listing-fuel">Motorină</span>
    <span class="listing-transmission">DSG</span>
    <span class="listing-city">Cluj-Napoca</span>
  </article>
</body>
</html>
"""


def _mock_response(status_code: int = 200, text: str = "", headers: dict | None = None) -> MagicMock:
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status_code
    resp.text = text
    resp.headers = headers or {}
    return resp


def test_base_collector_is_abstract():
    with pytest.raises(TypeError):
        BaseCollector("test")  # type: ignore[abstract]


def test_mock_collector_reads_snapshots_and_plain_list(tmp_path):
    c1 = MockCollector(SAMPLE_DATA_PATH, snapshot_key="rulare_anterioara")
    items1 = c1.collect()
    assert len(items1) == 15
    assert c1.snapshot_timestamp == "2026-12-10T10:00:00+00:00"

    plain_file = tmp_path / "plain.json"
    plain_file.write_text(json.dumps([{"id_extern": "p1", "titlu": "Test", "pret": "10.000 €"}]), encoding="utf-8")
    c2 = MockCollector(plain_file)
    items2 = c2.collect()
    assert len(items2) == 1
    assert items2[0]["id_extern"] == "p1"
    assert c2.snapshot_timestamp is None


def test_mock_collector_raises_for_missing_file_or_snapshot(tmp_path):
    with pytest.raises(CollectorError):
        MockCollector(tmp_path / "inexistent.json").collect()

    with pytest.raises(CollectorError):
        MockCollector(SAMPLE_DATA_PATH, snapshot_key="cheie_inexistenta").collect()


def test_html_collector_sets_user_agent_timeout_and_parses_cards():
    session = MagicMock(spec=requests.Session)
    session.headers = {}
    session.get.return_value = _mock_response(200, SAMPLE_HTML_PAGE)

    collector = HtmlCollector(
        source_name="demo_site",
        urls=["https://cars.example/lista?page=1"],
        selectors=HtmlSelectorConfig(),
        timeout=12.5,
        respect_robots_txt=False,
        session=session,
        sleep_fn=lambda _: None,
    )

    assert session.headers["User-Agent"] == DEFAULT_USER_AGENT

    listings = collector.collect()
    assert len(listings) == 2
    session.get.assert_called_once_with("https://cars.example/lista?page=1", timeout=12.5)

    first, second = listings
    assert first["id_extern"] == "ext-901"
    assert first["url"] == "https://cars.example/anunt/vw-golf-901"
    assert first["pret"] == "14.500 €"
    assert first["km"] == "145 000 km"
    assert first["combustibil"] == "Diesel / Motorină"

    # Al doilea card nu are data-listing-id => primește id deterministic derivat din URL/titlu
    assert second["id_extern"].startswith("demo_site-")
    assert second["oras"] == "Cluj-Napoca"


def test_html_collector_retries_with_exponential_backoff_and_succeeds():
    session = MagicMock(spec=requests.Session)
    session.headers = {}
    session.get.side_effect = [
        requests.Timeout("Connection timed out"),
        _mock_response(503, "Service Unavailable"),
        _mock_response(200, SAMPLE_HTML_PAGE),
    ]
    sleeps: list[float] = []

    collector = HtmlCollector(
        source_name="demo_site",
        urls=["https://cars.example/lista"],
        max_attempts=3,
        backoff_base=1.0,
        rate_limit_delay=0.0,
        respect_robots_txt=False,
        session=session,
        sleep_fn=sleeps.append,
    )

    listings = collector.collect()
    assert len(listings) == 2
    assert session.get.call_count == 3
    # Exponential backoff: 1.0 * 2^0 = 1.0s, apoi 1.0 * 2^1 = 2.0s
    assert sleeps == [1.0, 2.0]


def test_html_collector_fails_after_exhausting_retries():
    session = MagicMock(spec=requests.Session)
    session.headers = {}
    session.get.side_effect = requests.ConnectionError("Network down")
    sleeps: list[float] = []

    collector = HtmlCollector(
        source_name="demo_site",
        urls=["https://cars.example/lista"],
        max_attempts=3,
        backoff_base=0.5,
        rate_limit_delay=0.0,
        respect_robots_txt=False,
        fail_fast=True,
        session=session,
        sleep_fn=sleeps.append,
    )

    with pytest.raises(CollectorError, match="3 încercări"):
        collector.collect()

    assert session.get.call_count == 3
    assert sleeps == [0.5, 1.0]


def test_html_collector_does_not_retry_non_retryable_404():
    session = MagicMock(spec=requests.Session)
    session.headers = {}
    session.get.return_value = _mock_response(404, "Not Found")
    sleeps: list[float] = []

    collector = HtmlCollector(
        source_name="demo_site",
        urls=["https://cars.example/inexistent"],
        max_attempts=3,
        rate_limit_delay=0.0,
        respect_robots_txt=False,
        fail_fast=True,
        session=session,
        sleep_fn=sleeps.append,
    )

    with pytest.raises(CollectorError, match="HTTP 404"):
        collector.collect()

    assert session.get.call_count == 1
    assert sleeps == []


def test_html_collector_enforces_rate_limit_between_requests():
    session = MagicMock(spec=requests.Session)
    session.headers = {}
    session.get.return_value = _mock_response(200, "<html></html>")

    now = [100.0]
    sleeps: list[float] = []

    def fake_monotonic() -> float:
        return now[0]

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    collector = HtmlCollector(
        source_name="demo_site",
        urls=["https://cars.example/p1", "https://cars.example/p2"],
        rate_limit_delay=2.0,
        respect_robots_txt=False,
        session=session,
        sleep_fn=fake_sleep,
        monotonic_fn=fake_monotonic,
    )

    collector.collect()
    assert session.get.call_count == 2
    assert sleeps == [pytest.approx(2.0)]


def test_html_collector_respects_robots_txt():
    session = MagicMock(spec=requests.Session)
    session.headers = {}
    session.get.return_value = _mock_response(
        200,
        "User-agent: *\nDisallow: /privat/\nAllow: /public/\n",
    )

    collector = HtmlCollector(
        source_name="demo_site",
        urls=["https://cars.example/privat/lista"],
        respect_robots_txt=True,
        fail_fast=True,
        session=session,
        sleep_fn=lambda _: None,
    )

    with pytest.raises(CollectorError, match="robots.txt"):
        collector.collect()

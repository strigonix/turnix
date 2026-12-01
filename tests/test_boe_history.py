from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from turnix.boe import (
    BOE,
    BoeClient,
    BoeError,
    is_candidate,
    parse_island_tariffs,
    parse_summary,
    parse_tariff_table,
    parse_xml,
)
from turnix.database import Evidence
from turnix.models import Publication

HISTORICAL = Path(__file__).parent / "fixtures" / "historical"


def boe_fixture(boe_id: str) -> tuple[date, bytes, dict[str, bytes]]:
    path = HISTORICAL / boe_id
    xml = path.with_suffix(".xml").read_bytes()
    metadata = parse_xml(xml).find("metadatos")
    assert metadata is not None
    title = metadata.findtext("titulo")
    pdf_url = metadata.findtext("url_pdf")
    publication_day = metadata.findtext("fecha_publicacion")
    assert title and pdf_url and publication_day
    day = date.fromisoformat(publication_day)
    xml_url = f"{BOE}/diario_boe/xml.php?id={boe_id}"
    summary = f"""<response><status><code>200</code></status><data><sumario>
    <metadatos><fecha_publicacion>{day:%Y%m%d}</fecha_publicacion></metadatos>
    <diario numero="1"><seccion codigo="1"><departamento/></seccion></diario>
    <diario numero="2"><seccion codigo="1"><departamento>
    <epigrafe><item><titulo>{title}</titulo><identificador>{boe_id}</identificador>
    <url_html>{BOE}/diario_boe/txt.php?id={boe_id}</url_html>
    <url_xml>{xml_url}</url_xml><url_pdf>{pdf_url}</url_pdf></item></epigrafe>
    </departamento></seccion></diario></sumario></data></response>"""
    return day, summary.encode(), {xml_url: xml}


@pytest.fixture
def historical_sources() -> dict[str, bytes]:
    locations: dict[str, bytes] = {}
    for path in HISTORICAL.glob("*.xml"):
        day, summary, documents = boe_fixture(path.stem)
        locations[f"{BOE}/datosabiertos/api/boe/sumario/{day:%Y%m%d}"] = summary
        locations.update(documents)
    return locations


@pytest.mark.parametrize(
    ("boe_id", "accepted"),
    [
        ("BOE-A-2012-6242", False),
        ("BOE-A-2014-917", True),
        ("BOE-A-2008-16488", True),
    ],
)
def test_summary_distinguishes_auction_errata_from_tariff_errata(
    boe_id: str, accepted: bool
) -> None:
    day, summary, _ = boe_fixture(boe_id)
    candidates = parse_summary(summary, day)
    assert [candidate.boe_id for candidate in candidates] == ([boe_id] if accepted else [])


@pytest.mark.parametrize(
    ("title", "accepted"),
    [
        ("Corrección de errores de la tarifa de último recurso de gas natural.", True),
        (
            "Corrección de errores de la resolución por la que se publica la convocatoria "
            "para la fijación de la tarifa de último recurso de gas natural.",
            False,
        ),
        (
            "Corrección de errores de la orden sobre peajes aplicables al cálculo de la "
            "tarifa de último recurso de gas natural.",
            False,
        ),
        (
            "Corrección de errores de la resolución por la que se hace público el listado "
            "de comercializadoras de la tarifa de último recurso de gas natural.",
            False,
        ),
    ],
)
def test_title_must_identify_tariff_prices_as_the_subject(title: str, accepted: bool) -> None:
    assert is_candidate(title) is accepted


@pytest.mark.parametrize(
    ("boe_id", "start", "expected_tiers", "corrects"),
    [
        ("BOE-A-2008-11701", date(2008, 7, 12), 2, None),
        ("BOE-A-2008-16385", date(2008, 10, 12), 2, None),
        ("BOE-A-2008-16488", date(2008, 10, 12), 2, "BOE-A-2008-16385"),
        ("BOE-A-2008-21010", date(2009, 1, 1), 2, None),
        ("BOE-A-2009-10756", date(2009, 7, 1), 2, None),
        ("BOE-A-2010-14942", date(2010, 10, 1), 2, None),
        ("BOE-A-2010-20004", date(2011, 1, 1), 2, None),
        ("BOE-A-2012-5669", date(2012, 4, 28), 2, None),
        ("BOE-A-2012-8675", date(2012, 7, 1), 2, None),
        ("BOE-A-2013-624", date(2013, 1, 24), 0, None),
        ("BOE-A-2013-13804", date(2014, 1, 1), 2, None),
        ("BOE-A-2016-696", date(2016, 1, 1), 0, None),
        ("BOE-A-2017-3412", date(2017, 4, 1), 2, None),
        ("BOE-A-2019-18676", date(2020, 1, 1), 2, None),
        ("BOE-A-2022-22692", date(2023, 1, 1), 3, None),
        ("BOE-A-2023-15137", date(2023, 7, 1), 3, None),
        ("BOE-A-2023-15235", date(2023, 7, 1), 3, "BOE-A-2023-15137"),
        ("BOE-A-2024-13105", date(2024, 7, 1), 0, None),
    ],
)
def test_historical_formats_from_official_evidence(
    boe_id: str,
    start: date,
    expected_tiers: int,
    corrects: str | None,
    historical_sources: dict[str, bytes],
) -> None:
    day, summary, documents = boe_fixture(boe_id)
    known = historical_sources | {
        f"{BOE}/datosabiertos/api/boe/sumario/{day:%Y%m%d}": summary,
        **documents,
    }

    def fetch(request: httpx.Request) -> httpx.Response:
        assert request.headers["Accept"] == "application/xml"
        content = known.get(str(request.url))
        return httpx.Response(200, content=content) if content else httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        boe = BoeClient(client)
        candidates = boe.summary(day)
        assert candidates is not None
        assert [candidate.boe_id for candidate in candidates] == [boe_id]
        item = boe.evidence(candidates[0])
    if boe_id == "BOE-A-2024-13105":
        assert item is not None
        assert item.publication.continues_boe_id == "BOE-A-2024-6302"
        assert item.publication.insular_rate_source == boe_id
        assert len(item.publication.additional_tariffs) == 11
        assert item.publication.additional_tariffs[3].variable_cents == Decimal("4.095351")
    elif expected_tiers == 0:
        assert item is None
        return
    assert isinstance(item, Evidence)
    assert item.publication.effective_from == start
    assert item.publication.corrects == corrects
    assert [rate.tariff for rate in item.publication.tariffs] == [
        f"TUR.{tier}" for tier in range(1, expected_tiers + 1)
    ]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"punto segundo", b"punto primero"),
        (b"Debe decir:", b"Debe decir: El precio variable es 5,12345."),
        (
            "que estarán en vigor desde las cero horas del día 1 de enero".encode(),
            "que estarán en vigor desde las cero horas del día 2 de enero".encode(),
        ),
    ],
)
def test_uncertain_corrections_are_not_skipped(old: bytes, new: bytes) -> None:
    day, summary, documents = boe_fixture("BOE-A-2016-696")
    url, xml = next(iter(documents.items()))
    assert old in xml
    sources = {
        f"{BOE}/datosabiertos/api/boe/sumario/{day:%Y%m%d}": summary,
        url: xml.replace(old, new),
    }
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=sources[str(request.url)])
        )
    ) as client:
        boe = BoeClient(client)
        candidates = boe.summary(day)
        assert candidates
        with pytest.raises(BoeError, match="effective date"):
            boe.evidence(candidates[0])


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"apartado tercero", b"apartado primero"),
        (b"111.934", b"111.934; TUR.1 = 5,123456"),
    ],
)
def test_calculation_corrections_with_uncertain_scope_are_not_skipped(
    old: bytes, new: bytes
) -> None:
    day, summary, documents = boe_fixture("BOE-A-2013-624")
    url, xml = next(iter(documents.items()))
    assert old in xml
    sources = {
        f"{BOE}/datosabiertos/api/boe/sumario/{day:%Y%m%d}": summary,
        url: xml.replace(old, new),
    }
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=sources[str(request.url)])
        )
    ) as client:
        boe = BoeClient(client)
        candidates = boe.summary(day)
        assert candidates
        with pytest.raises(BoeError, match="Expected one TUR table"):
            boe.evidence(candidates[0])


def test_selects_natural_gas_section_even_if_island_table_comes_first() -> None:
    body = parse_xml((HISTORICAL / "BOE-A-2017-3412.xml").read_bytes()).find("texto")
    assert body is not None
    parts = list(body)
    natural, island, *_ = [i for i, element in enumerate(parts) if element.tag == "table"]
    island_first_value = parts[island].find("tbody/tr/td[2]/p")
    assert island_first_value is not None
    island_first_value.text = "99,99"
    body[:] = [
        *parts[: natural - 2],
        *parts[natural + 1 : island + 1],
        *parts[natural - 2 : natural + 1],
        *parts[island + 1 :],
    ]
    assert [
        (rate.fixed, rate.variable_cents) for rate in parse_tariff_table(body, date(2017, 4, 1))
    ] == [
        (Decimal("4.31"), Decimal("5.160230")),
        (Decimal("8.45"), Decimal("4.472830")),
    ]


def test_2017_island_tariffs_preserve_a_repeated_label_with_distinct_bands() -> None:
    body = parse_xml((HISTORICAL / "BOE-A-2017-7484.xml").read_bytes()).find("texto")
    assert body is not None
    tariffs = parse_island_tariffs(body)
    assert tariffs is not None
    repeated = [row for row in tariffs if row.label == "T.2"]
    assert len(repeated) == 2
    assert [row.fixed for row in repeated] == [Decimal("8.45"), Decimal("181.72")]
    assert repeated[0].consumption_band is not None
    assert repeated[1].consumption_band == "Consumo superior a 100.000 kWh/año"


def test_2012_resolution_keeps_natural_and_canary_tables_separate(
    historical_sources: dict[str, bytes],
) -> None:
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=historical_sources[str(request.url)])
        )
    ) as client:
        boe = BoeClient(client)
        candidates = boe.summary(date(2012, 12, 31))
        assert candidates
        item = boe.evidence(candidates[0])
    assert item is not None
    publication = item.publication
    assert publication.effective_from == date(2013, 1, 1)
    assert [(row.tariff, row.fixed, row.variable_cents) for row in publication.tariffs] == [
        ("TUR.1", Decimal("4.30"), Decimal("5.750871")),
        ("TUR.2", Decimal("8.580"), Decimal("5.078971")),
    ]
    assert publication.island_tariffs is not None
    assert {(row.product, row.geography) for row in publication.island_tariffs} == {
        ("natural_gas", "canary_islands")
    }
    assert all(row.consumption_band for row in publication.island_tariffs)
    assert [(row.label, row.fixed, row.variable_cents) for row in publication.island_tariffs] == [
        ("T.1", Decimal("4.30"), Decimal("5.750871")),
        ("T.2", Decimal("8.580"), Decimal("5.078971")),
        ("T.3", Decimal("59.06"), Decimal("4.472255")),
        ("T.4", Decimal("177.67"), Decimal("4.168755")),
    ]
    assert Publication.model_validate(publication.model_dump(mode="json")) == publication


def test_conflicting_effect_date_of_the_resolution_is_rejected() -> None:
    day, summary, documents = boe_fixture("BOE-A-2010-14942")
    url, xml = next(iter(documents.items()))
    own_effect = (
        "La presente Resolución surtirá efectos a partir del día siguiente al de su publicación"
    ).encode()
    assert own_effect in xml
    sources = {
        f"{BOE}/datosabiertos/api/boe/sumario/{day:%Y%m%d}": summary,
        url: xml.replace(
            own_effect, "La presente Resolución surtirá efectos el 2 de octubre de 2010".encode()
        ),
    }
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=sources[str(request.url)])
        )
    ) as client:
        boe = BoeClient(client)
        candidates = boe.summary(day)
        assert candidates
        with pytest.raises(BoeError, match="effective date"):
            boe.evidence(candidates[0])


@pytest.mark.parametrize("wrong_original_value", [False, True])
def test_textual_amendment_uses_the_original_resolution(
    historical_sources: dict[str, bytes], wrong_original_value: bool
) -> None:
    if wrong_original_value:
        url = f"{BOE}/diario_boe/xml.php?id=BOE-A-2014-917"
        historical_sources[url] = historical_sources[url].replace(b"5,725877", b"5,725878", 1)
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=historical_sources[str(request.url)])
        )
    ) as client:
        boe = BoeClient(client)
        candidates = boe.summary(date(2014, 1, 30))
        assert candidates
        if wrong_original_value:
            with pytest.raises(BoeError, match="does not match the original amount"):
                boe.evidence(candidates[0])
            return
        amended = boe.evidence(candidates[0])
        original = boe.referenced_evidence("BOE-A-2013-13804")
    assert amended is not None
    assert amended.publication.corrects == original.publication.source.boe_id
    assert amended.publication.effective_from == original.publication.effective_from
    assert amended.publication.effective_until == original.publication.effective_until
    assert [row.fixed for row in amended.publication.tariffs] == [
        row.fixed for row in original.publication.tariffs
    ]
    assert [row.variable_cents for row in original.publication.tariffs] == [
        Decimal("5.725877"),
        Decimal("5.038477"),
    ]
    assert [row.variable_cents for row in amended.publication.tariffs] == [
        Decimal("5.727308"),
        Decimal("5.039908"),
    ]

    regional = amended.publication.island_tariffs
    assert regional is not None
    assert [(rate.label, rate.fixed) for rate in regional[-2:]] == [
        ("T.3", Decimal("60.38")),
        ("T.4", Decimal("181.72")),
    ]

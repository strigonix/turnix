from datetime import date
from decimal import Decimal

import httpx
import pytest

from turnix.boe import BOE, BoeClient, BoeError, parse_summary, parse_xml
from turnix.database import Evidence

DAY = date(2026, 10, 1)
CANDIDATE = """<item><identificador>BOE-A-2026-20389</identificador>
<titulo>Resolución por la que se publica la tarifa de último recurso de gas natural.</titulo>
<url_pdf>https://www.boe.es/boe/dias/2026/10/01/pdfs/BOE-A-2026-20389.pdf</url_pdf>
<url_html>https://www.boe.es/diario_boe/txt.php?id=BOE-A-2026-20389</url_html>
<url_xml>https://www.boe.es/diario_boe/xml.php?id=BOE-A-2026-20389</url_xml></item>"""
SUMMARY = f"""<response><status><code>200</code></status><data><sumario>
<metadatos><fecha_publicacion>20261001</fecha_publicacion></metadatos>
<diario numero="243"><seccion codigo="1"><departamento codigo="0">
<epigrafe><item><titulo>Unrelated</titulo></item></epigrafe>
</departamento></seccion></diario>
<diario numero="244"><seccion codigo="1"><departamento codigo="0">
<epigrafe>{CANDIDATE}</epigrafe>
</departamento></seccion></diario></sumario></data></response>"""


def test_official_xml_has_four_resolutions(evidence_2026: list[Evidence]) -> None:
    assert [item.publication.effective_from for item in evidence_2026] == [
        date(2026, 1, 1),
        date(2026, 4, 1),
        date(2026, 7, 1),
        DAY,
    ]
    october = evidence_2026[-1].publication
    assert october.source.boe_id == "BOE-A-2026-20389"
    assert october.source.resolution_date == date(2026, 9, 30)
    assert [(r.fixed, r.variable) for r in october.tariffs] == [
        (Decimal("3.83"), Decimal("0.05252590")),
        (Decimal("8.17"), Decimal("0.05042762")),
        (Decimal("19.32"), Decimal("0.04698799")),
    ]


def test_document_identity_must_match_summary(evidence_2026: list[Evidence]) -> None:
    def fetch(request: httpx.Request) -> httpx.Response:
        assert request.headers["Accept"] == "application/xml"
        if "/sumario/" in request.url.path:
            return httpx.Response(200, content=SUMMARY.encode())
        assert request.url.path == "/diario_boe/xml.php"
        return httpx.Response(200, content=evidence_2026[0].xml)

    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        boe = BoeClient(client)
        candidates = boe.summary(DAY)
        assert candidates is not None
        with pytest.raises(BoeError, match="metadata does not match"):
            boe.evidence(candidates[0])


def test_extraordinary_summary_and_missing_date() -> None:
    requests: list[str] = []

    def transport(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if request.url.path.endswith("20261001"):
            return httpx.Response(200, content=SUMMARY.encode())
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        source = BoeClient(client)
        results = source.summary(DAY)
        assert results is not None
        assert [item.boe_id for item in results] == ["BOE-A-2026-20389"]
        assert source.summary(date(2026, 10, 2)) is None
    assert requests == [
        "/datosabiertos/api/boe/sumario/20261001",
        "/datosabiertos/api/boe/sumario/20261002",
    ]


def test_rejects_unsafe_xml_wrong_date_and_unknown_hosts() -> None:
    with pytest.raises(BoeError, match="malformed"):
        parse_xml(b"<!DOCTYPE doc><doc />")
    with pytest.raises(BoeError, match="publication date"):
        parse_summary(SUMMARY.encode(), date(2026, 10, 2))
    with pytest.raises(BoeError, match="source URL"):
        parse_summary(SUMMARY.replace(BOE, "https://example.invalid").encode(), DAY)

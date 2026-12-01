from datetime import date
from decimal import Decimal

import httpx
import pytest

from turnix.boc import fiscal_documents, issue_list
from turnix.boe import BoeError
from turnix.fiscal_canary import canary_measures, corrected_article
from turnix.fiscal_indices import INE_CANARY_FUELS, CanaryFuelIndex, FiscalIndexPending
from turnix.fiscal_rules import FiscalPublication, effective_catalog

OCTOBER = date(2026, 10, 1)
NOVEMBER = date(2026, 11, 1)
DECEMBER = date(2026, 12, 1)
JANUARY = date(2027, 1, 1)
URL = "https://sede.gobiernodecanarias.org/boc/boc-a-2026-196-3375.pdf"
CLAUSE = (
    "excepcionalmente y con efectos desde la entrada en vigor y hasta el dia 31 de "
    "diciembre de 2026, sera aplicable el tipo cero a la entrega o importacion de "
    "petroleo, el gas, briquetas y madera."
)
CONDITION = (
    "si en el mes de {index} la variacion en canarias del ipc de las gasolinas y gasoleos "
    "no supera en mas de un 15 por ciento el ipc del mismo mes del ano anterior, "
    "la reduccion dejara de aplicarse en el mes de {month}."
)
ARTICLE = " ".join(
    (
        CLAUSE,
        CONDITION.format(index="septiembre", month="noviembre"),
        CONDITION.format(index="octubre", month="diciembre"),
    )
)


def test_boc_discovery_accepts_only_matching_official_documents() -> None:
    archive = b"""
      <a href="/boc/2026/196/index.html" title="BOC (2026-09-30)">196</a>
      <a href="/boc/2025/196/index.html" title="BOC (2025-09-30)">old</a>
    """
    [issue] = issue_list(archive, 2026)
    assert issue.day == date(2026, 9, 30)
    summary = f"""
     <a href="{URL}">DECRETO ley 6/2026, de medidas tributarias</a>
     <a href="{URL.replace("sede.gobiernodecanarias.org", "example.org")}">
        Decreto ley 7/2026, de medidas tributarias</a>
     <a href="{URL}">Resolución que convalida el Decreto ley 6/2026 de medidas tributarias</a>
    """.encode()
    [document] = fiscal_documents(summary, issue)
    assert document.identifier == "BOC-A-2026-196-3375"


def test_correction_changes_gas_scope_and_preserves_original_conditions() -> None:
    original = CLAUSE.replace("el gas, ", "")
    tail = " " + CONDITION.format(index="octubre", month="diciembre")
    notice = f"En el primer párrafo del artículo 1: Donde dice: «{original}» Debe decir: «{CLAUSE}»"
    assert corrected_article((1, original + tail), notice) == (1, CLAUSE + tail)
    with pytest.raises(BoeError, match="does not match"):
        corrected_article((2, original + tail), notice)


def test_index_threshold_and_pending_month_are_handled_independently() -> None:
    def observe(month: date) -> Decimal:
        if month.month == 10:
            raise FiscalIndexPending("October not published.")
        return Decimal("15")

    measures, observations = canary_measures(ARTICLE, OCTOBER, URL, observe)
    assert [(m.rule.tax.valid_from, m.rule.tax.valid_until, m.verified) for m in measures] == [
        (OCTOBER, NOVEMBER, True),
        (DECEMBER, JANUARY, False),
    ]
    [observation] = observations
    assert observation.source == INE_CANARY_FUELS
    publication = FiscalPublication(
        boe_id="BOC-A-2026-196-3375",
        title="Decreto ley 6/2026",
        published_on=date(2026, 9, 30),
        html_url=URL,
        xml_url=None,
        measures=measures,
        indices=observations,
    )
    [active] = effective_catalog((), [publication])
    assert active.tax.valid_until == NOVEMBER


def test_canary_index_validates_the_actual_ine_annual_series() -> None:
    def fetch(request: httpx.Request) -> httpx.Response:
        assert str(request.url).startswith(INE_CANARY_FUELS)
        assert request.url.params["date"] == "20260101:20261231"
        return httpx.Response(
            200,
            json={
                "COD": "IPC303655",
                "Nombre": "Canarias. Carburantes y combustibles. Variación anual. ",
                "Data": [
                    {
                        "Anyo": 2026,
                        "FK_Periodo": 9,
                        "FK_TipoDato": 1,
                        "Secreto": False,
                        "Valor": 35.0,
                    }
                ],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        index = CanaryFuelIndex(client)
        assert index.rate(date(2026, 9, 1)) == Decimal("35.0")
        with pytest.raises(FiscalIndexPending):
            index.rate(date(2026, 10, 1))

from datetime import date
from decimal import Decimal

import pytest

from turnix.boe import BoeError, Candidate
from turnix.fiscal_boe import parse_fiscal_document
from turnix.fiscal_rules import catalog_differences, effective_catalog

DAY = date(2023, 12, 28)
BOE_ID = "BOE-A-2023-26452"
URL = f"https://www.boe.es/diario_boe/txt.php?id={BOE_ID}"
CANDIDATE = Candidate(BOE_ID, "Medidas fiscales", DAY, URL, URL.replace("txt.php", "xml.php"))


def document(text: str) -> bytes:
    return f"""<documento><metadatos><identificador>{BOE_ID}</identificador>
    <titulo>Medidas fiscales</titulo><fecha_publicacion>20231228</fecha_publicacion>
    <fecha_vigencia>20231229</fecha_vigencia></metadatos><texto>{text}</texto></documento>""".encode()


def test_effective_dates_come_from_gas_clause() -> None:
    xml = document("""
      <p>Referencias históricas desde el 1 de enero de 2015.</p>
      <p class="articulo">Artículo 21. Tipo del Impuesto sobre el Valor Añadido
        aplicable temporalmente a productos energéticos.</p>
      <p>Con efectos desde el 1 de enero de 2024 y vigencia hasta el 31 de diciembre de 2024,
        se aplicará el tipo del 10 por ciento del Impuesto sobre el Valor Añadido a las entregas,
        importaciones y adquisiciones intracomunitarias de energía eléctrica.</p>
      <p>Con efectos desde el 1 de enero de 2024 y vigencia hasta el 31 de marzo de 2024,
        se aplicará el tipo del 10 por ciento del Impuesto sobre el Valor Añadido a las entregas,
        importaciones y adquisiciones intracomunitarias de gas natural.</p>
    """)
    publication = parse_fiscal_document(CANDIDATE, xml)
    assert publication is not None
    [measure] = publication.measures
    assert measure.temporary
    assert measure.rule.tax.valid_from == date(2024, 1, 1)
    assert measure.rule.tax.valid_until == date(2024, 4, 1)
    assert measure.rule.tax.rate == Decimal("10")


def test_unsupported_gas_tax_never_activates_other_rules_from_same_document() -> None:
    xml = document("""
      <p class="articulo">Artículo 1. Impuesto sobre el Valor Añadido.</p>
      <p>Con efectos desde el 1 de enero de 2024 se modifica el apartado uno del artículo 90.
        El impuesto se exigirá al tipo del 21 por ciento.</p>
      <p class="articulo">Artículo 2. Tipo del Impuesto sobre el Valor Añadido de gas natural.</p>
      <p>El tipo se determinará mediante la referencia a un índice de mercado.</p>
    """)
    with pytest.raises(BoeError, match="requires interpretation"):
        parse_fiscal_document(CANDIDATE, xml)


def test_temporary_gas_rate_returns_to_permanent_rate() -> None:
    xml = document("""
      <p class="articulo">Artículo 1. Impuesto sobre el Valor Añadido.</p>
      <p>Con efectos desde el 1 de enero de 2024 se modifica el apartado uno del artículo 90.
        El impuesto se exigirá al tipo del 21 por ciento.</p>
      <p class="articulo">Artículo 2. Tipo del Impuesto sobre el Valor Añadido de gas natural.</p>
      <p>Con efectos desde el 1 de enero de 2024 y vigencia hasta el 31 de marzo de 2024,
        se aplicará el tipo del 10 por ciento del Impuesto sobre el Valor Añadido a las entregas,
        importaciones y adquisiciones intracomunitarias de gas natural.</p>
    """)
    publication = parse_fiscal_document(CANDIDATE, xml)
    assert publication is not None
    catalog = effective_catalog((), [publication])
    assert [(rule.tax.valid_from, rule.tax.rate) for rule in catalog] == [
        (date(2024, 1, 1), Decimal("10")),
        (date(2024, 4, 1), Decimal("21")),
    ]
    assert {entry["status"] for entry in catalog_differences(catalog, [publication])} == {"matches"}


def test_monthly_excise_uses_published_official_index() -> None:
    xml = document("""
      <p class="articulo">Artículo 5. Tipos del Impuesto sobre Hidrocarburos
        aplicables en el mes de julio de 2024.</p>
      <p>Epígrafe 1.10.1 Gas natural destinado a usos distintos a los de carburante:
         0,65 euros por gigajulio.</p>
      <p>Si en el mes de mayo de 2024 el IPC de la subclase 04.5.2.1 Gas natural
        supera en más de un 15 por ciento, durante el mes de julio el tipo será de
        0,3 euros por gigajulio.</p>
    """)

    def index(month: date) -> Decimal:
        assert month == date(2024, 5, 1)
        return Decimal("16")

    publication = parse_fiscal_document(CANDIDATE, xml, index)
    assert publication is not None
    [measure] = publication.measures
    assert measure.rule.tax.rate == Decimal("0.3")
    assert measure.rule.tax.valid_from == date(2024, 7, 1)
    assert measure.rule.tax.valid_until == date(2024, 8, 1)
    assert publication.indices[0].variation == Decimal("16")

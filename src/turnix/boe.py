import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from threading import Event
from time import sleep
from typing import Literal, cast
from urllib.parse import urlsplit
from xml.etree.ElementTree import Element

import httpx
from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring
from sqlalchemy.exc import SQLAlchemyError

from turnix.config import BOE_START, FIRST_MARKET_PRICES, HISTORY_START
from turnix.database import Database, Evidence, PublicationConflict, Scan
from turnix.migrations import MigrationError
from turnix.models import (
    InsularGeography,
    IslandTariffAmount,
    Publication,
    PublishedTariffAmount,
    Source,
    TariffAmount,
    TariffId,
    TariffProduct,
)

BOE = "https://www.boe.es"
BOE_ID = re.compile(r"BOE-A-\d{4}-\d+")
TARIFF_IDS: tuple[TariffId, ...] = ("TUR.1", "TUR.2", "TUR.3")
MONTHS = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)
SPANISH_DATE = r"(\d{1,2}) de (" + "|".join(MONTHS) + r") de[ l]* (\d{4})"
EFFECTIVE = re.compile(
    r"precios sin impuestos de la tarifa de ultimo recurso (?:de suministro )?de gas natural "
    r"(?:(?:para la tur\.1, tur\.2 y tur\.3|aplicables a consumidores con consumo anual "
    r"igual o inferior a[\d. ]+kwh),? )?(?:que estaran )?en vigor desde "
    r"las cero horas del dia " + SPANISH_DATE
)
RESOLUTION_EFFECT = r"\b(?:la presente|esta) resolucion (?:surtira efectos|entrara en vigor) "
EFFECT_CLAUSE = re.compile(RESOLUTION_EFFECT + r"el " + SPANISH_DATE)
LEGACY_EFFECTIVE = re.compile(
    r"desde las cero horas del dia " + SPANISH_DATE + r",? los precios maximos de la tarifa"
)
ORDER_EFFECTIVE = re.compile(
    r"la presente orden entrara en vigor a las cero horas del " + SPANISH_DATE
)
DECLARED_PRICE_DATE = re.compile(
    r"dicta los precios que estaran en vigor desde las cero horas del dia " + SPANISH_DATE
)
RELATIVE_EFFECT = re.compile(
    RESOLUTION_EFFECT + r"(?:a partir d)?el (dia siguiente|mismo dia) (?:al )?de su publicacion"
)
CONTINUITY = re.compile(r"seran los mismos publicados en la resolucion de " + SPANISH_DATE)
CORRECTION = re.compile(r"\b(correccion|rectificacion|modificacion)\b")
AUTHORITIES = {
    "ministerio para la transicion ecologica y el reto demografico",
    "ministerio para la transicion ecologica",
    "ministerio de energia turismo y agenda digital",
    "ministerio de industria energia y turismo",
    "ministerio de industria turismo y comercio",
}
TUR_SUBJECT = (
    r"(?:la |las )?(?:nuevas? )?tarifas? (?:del? suministro )?de ultimo recurso "
    r"(?:de suministro )?de gas natural\b"
)
PRICE_TITLE = re.compile(
    r"\bse (?:publican?|hacen? public[oa]s?) (?:los precios(?: maximos)? de )?" + TUR_SUBJECT
)
DIRECT_TARIFF_CORRECTION = re.compile(
    r"^(?:correccion|rectificacion|modificacion)(?: de (?:errores|erratas))? (?:de |en |a )"
    + TUR_SUBJECT
)
THREE_TIERS = date(2021, 10, 1)
TARIFF_ROW = re.compile(r"^(T(?:UR)?\.\s*(?:RL)?([1-9]\d*))\b")
ISLAND_TARIFF_SECTION = re.compile(
    r"(?:precios sin impuestos|tarifa a aplicar).*"
    r"(?:gas(?:es)? manufacturado|aire propanado|consumidores de las islas canarias)"
)
NATURAL_TARIFF_SECTION = re.compile(
    r"precios (?:sin impuestos|maximos) de la tarifa de ultimo recurso "
    r"(?:de suministro )?de gas natural\b"
    r"|tabla del articulo primero se sustituye"
)
OTHER_TARIFF_SECTION = re.compile(
    r"precios sin impuestos.*(?:gas(?:es)? manufacturado|aire propanado|restantes tarifas)"
    r"|tabla del articulo (?:segundo|tercero|cuarto) se sustituye"
)
ISLAND_HEADING_CORRECTION = re.compile(
    r"en el (?:punto|apartado|articulo) segundo, donde dice: «([^»]+)»\.? "
    r"debe decir: «([^»]+)»"
)
CALCULATION_CORRECTION = re.compile(
    r"^advertido (?:un )?error en el apartado tercero de la resolucion\b.*? "
    r"donde dice: «([^»]+)»\.? debe decir: «([^»]+)»\.?"
    r"(?= la presente resolucion| contra la presente resolucion| madrid,|$)"
)
SHIP_VOLUME_PARAMETER = re.compile(
    r"tmbuque = \d{1,3}(?:\.\d{3})*(?:,\d+)? m3( \(actualizado en la resolucion [^)]+\))?"
)
HEADING_START = "los precios sin impuestos de la tarifa de suministro de gas natural aplicables a "
HEADING_END = re.compile(
    r"desde las cero horas del dia " + SPANISH_DATE + r", seran los indicados a continuacion:$"
)
LEGACY_ORDERS = {"BOE-A-2008-16385", "BOE-A-2008-21010"}
OCTOBER_ERRATUM = "BOE-A-2008-16488"
LEGACY_CALENDAR = date(2009, 7, 1)
CAP_BYTES = 8 * 1024 * 1024
DECIMAL = r"\d{1,6},\d{1,10}"
ISLAND_DECIMAL = re.compile(r"(?:\d+|\d{1,3}(?:\.\d{3})+),\d{1,10}")
TableScope = Literal["natural", "natural_additional", "canary_natural", "island", "other"]
TARIFF_AMENDMENT_SECTION = re.compile(
    r"^en la pagina \d+[,.]? (?:en el )?apartado primero \(tabla\),?\s*"
)
TARIFF_AMENDMENT = re.compile(
    r"termino (fijo|variable) tur\.(?:rl)?([123])(?: «[^»]+»)?"
    r",? donde dice:? «(" + DECIMAL + r")»,? debe decir:? «(" + DECIMAL + r")»\.?\s*"
)
BACKFILL_BATCH = 28
LOG = logging.getLogger(__name__)


class BoeError(ValueError):
    pass


class TariffReferenceRequired(BoeError):
    def __init__(self, boe_id: str) -> None:
        super().__init__("The correction inherits the original tariff validity.")
        self.boe_id = boe_id


class OutOfScopeCorrection(BoeError):
    pass


class UnchangedTariffs(BoeError):
    def __init__(self, effective_from: date, previous_resolution: date) -> None:
        super().__init__("The BOE expressly retains the previous tariff amounts.")
        self.effective_from = effective_from
        self.previous_resolution = previous_resolution


@dataclass(frozen=True, slots=True)
class Candidate:
    boe_id: str
    title: str
    published_on: date
    html_url: str
    xml_url: str


def plain(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    return " ".join("".join(c for c in normalized if not unicodedata.combining(c)).lower().split())


def node_text(element: Element) -> str:
    return " ".join("".join(element.itertext()).split())


def fiscal_date(match: re.Match[str]) -> date:
    day, month, year = match.groups()
    return date(int(year), MONTHS.index(month) + 1, int(day))


def parse_xml(data: bytes) -> Element:
    try:
        return fromstring(data, forbid_dtd=True)
    except DefusedXmlException, ValueError, SyntaxError:
        raise BoeError("The BOE XML is malformed or contains unsupported declarations.") from None


def required(element: Element, path: str) -> str:
    value = element.findtext(path, "").strip()
    if not value:
        raise BoeError("An expected BOE XML field is missing.")
    return value


def is_candidate(title: str, boe_id: str = "") -> bool:
    name = plain(title)
    if boe_id in LEGACY_ORDERS | {OCTOBER_ERRATUM}:
        return "tarifa" in name and "ultimo recurso" in name
    if DIRECT_TARIFF_CORRECTION.match(name):
        return True
    return bool(
        (name.startswith("resolucion") or CORRECTION.match(name)) and PRICE_TITLE.search(name)
    )


def parse_summary(
    data: bytes, day: date, select_candidate: Callable[[str, str], bool] = is_candidate
) -> list[Candidate]:
    root = parse_xml(data)
    if (
        root.tag != "response"
        or root.findtext("status/code") != "200"
        or root.findtext("data/sumario/metadatos/fecha_publicacion") != day.strftime("%Y%m%d")
        or not root.findall("./data/sumario/diario")
    ):
        raise BoeError("The BOE summary does not match the requested publication date.")
    result: dict[str, Candidate] = {}
    for section in root.findall("./data/sumario/diario/seccion"):
        if section.get("codigo") not in {"1", "3"}:
            continue
        for department in section.findall("./departamento"):
            for item in department.findall(".//item"):
                title = required(item, "titulo")
                if not select_candidate(title, item.findtext("identificador") or ""):
                    continue
                boe_id = required(item, "identificador")
                if not BOE_ID.fullmatch(boe_id):
                    raise BoeError("A BOE candidate has an invalid BOE identifier.")
                links = [required(item, f"url_{kind}") for kind in ("html", "xml")]
                if not all(official_url(link, boe_id) for link in links):
                    raise BoeError("A BOE candidate has an unexpected source URL.")
                candidate = Candidate(boe_id, title, day, *links)
                if boe_id in result and result[boe_id] != candidate:
                    raise BoeError("A BOE identifier appears with conflicting metadata.")
                result[boe_id] = candidate
    return list(result.values())


def official_url(url: str, boe_id: str) -> bool:
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and parts.netloc in {"www.boe.es", "boe.es"}
        and parts.query == f"id={boe_id}"
    )


def table_scopes(body: Element) -> dict[Element, TableScope | None]:
    scopes: dict[Element, TableScope | None] = {}
    scope: TableScope | None = None
    for element in body:
        if element.tag == "table":
            scopes[element] = scope
        elif element.tag == "p":
            paragraph = plain(node_text(element))
            if element.get("class") == "articulo":
                scope = None
            if ISLAND_TARIFF_SECTION.search(paragraph):
                if (
                    "consumidores de las islas canarias" in paragraph
                    and "manufacturad" not in paragraph
                    and "aire propanado" not in paragraph
                ):
                    scope = "canary_natural"
                else:
                    scope = "island"
            elif re.search(r"precios sin impuestos.*restantes tarifas", paragraph):
                scope = "natural_additional"
            elif OTHER_TARIFF_SECTION.search(paragraph):
                scope = "other"
            elif NATURAL_TARIFF_SECTION.search(paragraph):
                scope = "natural"
    return scopes


def tariff_rows(table: Element) -> list[list[str]]:
    rows = [[node_text(cell) for cell in row] for row in table.findall(".//tr")]
    first = next((i for i, row in enumerate(rows) if row and TARIFF_ROW.match(row[0])), None)
    if first is None:
        return []
    header = plain(" ".join(" ".join(row) for row in rows[:first])).replace(" ", "")
    if not (
        re.search(r"(?:€|euros?)?/cliente\)?[-/]?mes", header)
        and re.search(r"(?:cent\.?|c€)/kwh", header)
    ):
        return []
    return rows[first:]


def parse_amounts(row: list[str], pattern: str | re.Pattern[str]) -> tuple[Decimal, Decimal]:
    values = [cell.strip(" «»") for cell in row[-2:]]
    if len(row) not in {3, 4} or not all(re.fullmatch(pattern, value) for value in values):
        raise BoeError("The tariff row is malformed.")
    fixed, variable = (Decimal(value.replace(".", "").replace(",", ".")) for value in values)
    if fixed <= 0 or variable <= 0:
        raise BoeError("The tariff values must be positive.")
    return fixed, variable


def natural_tariff_rows(body: Element) -> list[list[str]]:
    scopes = table_scopes(body)
    selected_scope = "natural" if "natural" in scopes.values() else None
    tables = [
        rows
        for table in body.findall(".//table")
        if scopes.get(table) == selected_scope and (rows := tariff_rows(table))
    ]
    if len(tables) != 1:
        raise BoeError("Expected one TUR table with fixed and variable tariff units.")
    return tables[0]


def parse_tariff_table(body: Element, effective_from: date) -> list[TariffAmount]:
    rates: dict[TariffId, TariffAmount] = {}
    max_tier = 2 if effective_from < LEGACY_CALENDAR else 3
    for row in natural_tariff_rows(body):
        if not row or not (match := TARIFF_ROW.match(row[0])) or int(match[2]) > max_tier:
            continue
        tariff = cast(TariffId, f"TUR.{match[2]}")
        if tariff in rates:
            raise BoeError("The residential tariff row is duplicated.")
        fixed, variable_cents = parse_amounts(row, DECIMAL)
        rates[tariff] = TariffAmount(
            tariff=tariff,
            fixed=fixed,
            variable_cents=variable_cents,
            consumption_band=consumption_band(row, match),
        )
    expected = TARIFF_IDS[:2] if effective_from < THREE_TIERS else TARIFF_IDS
    if set(rates) != set(expected):
        raise BoeError("The table does not contain all residential tariff categories.")
    return [rates[tariff] for tariff in expected]


def consumption_band(row: list[str], match: re.Match[str]) -> str | None:
    band = row[1] if len(row) == 4 else row[0][match.end() :].strip()
    return band or None


def additional_tariff_rates(
    rows: list[list[str]], included: list[TariffAmount]
) -> list[PublishedTariffAmount]:
    used = {int(rate.tariff[-1]) for rate in included}
    rates = []
    for row in rows:
        match = TARIFF_ROW.match(row[0])
        if match is None or int(match[2]) in used:
            continue
        fixed, variable = parse_amounts(row, ISLAND_DECIMAL)
        rates.append(
            PublishedTariffAmount(
                label=match[1],
                fixed=fixed,
                variable_cents=variable,
                consumption_band=consumption_band(row, match),
            )
        )
    return rates


def regional_rates(
    table: Element, product: TariffProduct, geography: InsularGeography
) -> list[IslandTariffAmount]:
    rates = []
    bands: dict[str, set[str]] = {}
    for row in tariff_rows(table):
        if not (match := TARIFF_ROW.match(row[0])):
            continue
        label = match[1]
        fixed, variable_cents = parse_amounts(row, ISLAND_DECIMAL)
        band = consumption_band(row, match)
        normalized_band = plain(band or "")
        existing = bands.setdefault(label, set())
        if existing and (not normalized_band or "" in existing or normalized_band in existing):
            raise BoeError("The regional tariff repeats a label without distinct bands.")
        existing.add(normalized_band)
        rates.append(
            IslandTariffAmount(
                product=product,
                geography=geography,
                label=label,
                fixed=fixed,
                variable_cents=variable_cents,
                consumption_band=band,
            )
        )
    return rates


def parse_island_tariffs(
    body: Element, boe_id: str = "", original: Publication | None = None
) -> list[IslandTariffAmount] | None:
    rates = []
    seen = set()
    for table, scope in table_scopes(body).items():
        if scope not in {"canary_natural", "island"}:
            continue
        # BOE-A-2015-3447 corrected the supply scope of the January 2015 table.
        table_rates = (
            regional_rates(table, "natural_gas", "canary_islands")
            if scope == "canary_natural" and boe_id != "BOE-A-2014-13618"
            else regional_rates(table, "manufactured_gas_or_propanated_air", "insular_transition")
        )
        for rate in table_rates:
            key = (rate.product, rate.geography, rate.label, plain(rate.consumption_band or ""))
            if key in seen:
                raise BoeError("The regional tariff table is duplicated.")
            seen.add(key)
        rates.extend(table_rates)

    if original is not None and any(
        "apartado segundo, se sustituye la tabla" in plain(node_text(paragraph))
        for paragraph in body.findall("p")
    ):
        original_rates = original.island_tariffs or []
        series = {(rate.product, rate.geography) for rate in original_rates}
        tables = [table for table in body.findall("table") if tariff_rows(table)]
        if rates or len(series) != 1 or len(tables) != 2:
            raise BoeError("The correction does not identify a single regional tariff table.")
        ((product, geography),) = series
        before, after = (regional_rates(table, product, geography) for table in tables)

        def terms(entries: list[IslandTariffAmount]) -> list[tuple[str, Decimal, Decimal]]:
            return [(entry.label, entry.fixed, entry.variable_cents) for entry in entries]

        if terms(before) != terms(original_rates) or not after:
            raise BoeError("The regional correction does not match the published tariff table.")
        rates = after
    return rates or None


def effective_date(text: str, published_on: date) -> date:
    heading = text.split("donde dice", maxsplit=1)[0]
    prices = {
        fiscal_date(match)
        for pattern in (EFFECTIVE, LEGACY_EFFECTIVE, DECLARED_PRICE_DATE)
        for match in pattern.finditer(heading)
    }
    clauses = {fiscal_date(match) for match in EFFECT_CLAUSE.finditer(text)}
    if not clauses and (relative := RELATIVE_EFFECT.search(text)):
        clauses.add(published_on + timedelta(days=int(relative[1] == "dia siguiente")))
        # Older resolutions can distinguish entry into force from the start of the price.
        if len(prices) == 1 and min(prices) >= min(clauses):
            return prices.pop()
    if not prices:
        prices = clauses
    if len(prices) != 1 or not clauses or not clauses.issubset(prices):
        raise BoeError("The BOE effective date is missing, unsupported or inconsistent.")
    return prices.pop()


def is_island_heading_correction(body: Element, text: str) -> bool:
    if text.count("donde dice") != 1 or text.count("debe decir") != 1:
        return False
    match = ISLAND_HEADING_CORRECTION.search(text)
    if match is None or body.find(".//table") is not None:
        return False
    before, after = match.groups()
    if not (before.startswith(HEADING_START) and after.startswith(HEADING_START)):
        return False
    if not (
        "consumidores de las islas canarias" in before
        and "territorios insulares" in after
        and OTHER_TARIFF_SECTION.search(after)
    ):
        return False
    if re.search(r"\d+[,.]\d+|€|cent\s*/\s*kwh", before + " " + after):
        return False
    old_date, new_date = HEADING_END.search(before), HEADING_END.search(after)
    return (
        old_date is not None
        and new_date is not None
        and fiscal_date(old_date) == fiscal_date(new_date)
    )


def is_calculation_parameter_correction(body: Element, text: str) -> bool:
    if text.count("donde dice") != 1 or text.count("debe decir") != 1:
        return False
    match = CALCULATION_CORRECTION.match(text)
    if match is None or body.find(".//table") is not None:
        return False
    before, after = (SHIP_VOLUME_PARAMETER.fullmatch(value) for value in match.groups())
    return before is not None and after is not None and before[1] == after[1]


@dataclass(frozen=True, slots=True)
class TariffAmendment:
    tariff: TariffId
    field: Literal["fixed", "variable_cents"]
    previous: Decimal
    replacement: Decimal


def tariff_amendments(body: Element) -> list[TariffAmendment]:
    amendments = []
    for paragraph in body.findall("p"):
        text = plain(node_text(paragraph))
        if (section := TARIFF_AMENDMENT_SECTION.match(text)) is None:
            continue
        position = section.end()
        if position == len(text):
            raise BoeError("The tariff amendment has no replacement amounts.")
        while position < len(text):
            match = TARIFF_AMENDMENT.match(text, position)
            if match is None:
                raise BoeError("The tariff amendment contains unsupported instructions.")
            term, tier, old, new = match.groups()
            amendments.append(
                TariffAmendment(
                    tariff=cast(TariffId, f"TUR.{tier}"),
                    field="fixed" if term == "fijo" else "variable_cents",
                    previous=Decimal(old.replace(",", ".")),
                    replacement=Decimal(new.replace(",", ".")),
                )
            )
            position = match.end()
    return amendments


def apply_tariff_amendments(
    original: Publication, amendments: list[TariffAmendment]
) -> list[TariffAmount]:
    tariffs = {tariff.tariff: tariff.model_copy() for tariff in original.tariffs}
    changed = set()
    for amendment in amendments:
        key = (amendment.tariff, amendment.field)
        tariff = tariffs.get(amendment.tariff)
        if (
            tariff is None
            or key in changed
            or getattr(tariff, amendment.field) != amendment.previous
        ):
            raise BoeError("The tariff amendment does not match the original amount.")
        if amendment.replacement <= 0:
            raise BoeError("The amended tariff amount must be positive.")
        setattr(tariff, amendment.field, amendment.replacement)
        changed.add(key)
    return list(tariffs.values())


def parse_publication(
    candidate: Candidate,
    xml: bytes,
    original: Publication | None = None,
    *,
    continued: Publication | None = None,
) -> Publication:
    root = parse_xml(xml)
    info = root.find("metadatos")
    body = root.find("texto")
    if root.tag != "documento" or info is None or body is None:
        raise BoeError("The BOE document has an unexpected XML structure.")
    title = required(info, "titulo")
    department = plain(required(info, "departamento")).replace(",", "")
    kind = plain(required(info, "rango"))
    normalized_title = plain(title)
    correction = bool(CORRECTION.match(normalized_title)) or (
        "por la que se corrigen errores en la de " in normalized_title
    )
    legacy_order = candidate.boe_id in LEGACY_ORDERS
    legacy_erratum = candidate.boe_id == OCTOBER_ERRATUM
    if (
        required(info, "identificador") != candidate.boe_id
        or required(info, "fecha_publicacion") != candidate.published_on.strftime("%Y%m%d")
        or plain(title) != plain(candidate.title)
        or department not in AUTHORITIES
        or (kind != "resolucion" and not correction and not (legacy_order and kind == "orden"))
    ):
        raise BoeError("The document metadata does not match the summary and tariff authority.")
    body_text = plain(" ".join(node_text(element) for element in body if element.tag == "p"))
    heading = body_text.split("donde dice", maxsplit=1)[0]
    resolution_date = info.findtext("fecha_disposicion", "").strip()
    if correction and not resolution_date:
        resolved_on = candidate.published_on
    else:
        resolved_on = datetime.strptime(resolution_date, "%Y%m%d").date()
    if resolved_on > candidate.published_on:
        raise BoeError("The resolution date is later than its publication date.")
    related = set(BOE_ID.findall(" ".join(node_text(element) for element in body)))
    related.update(
        ref.get("referencia", "")
        for ref in root.findall("analisis/referencias/anteriores/anterior")
        if plain(ref.findtext("palabra") or "").startswith(("corrige", "rectifica"))
    )
    related.discard(candidate.boe_id)
    if legacy_erratum:
        if not any(
            ref.get("referencia") == "BOE-A-2008-16385"
            for ref in root.findall("analisis/referencias/anteriores/anterior")
        ):
            raise BoeError("The historic erratum is missing its official BOE reference.")
        related = {"BOE-A-2008-16385"}
    if correction and len(related) != 1:
        raise BoeError("The correction must unambiguously reference the original BOE identifier.")
    if correction and is_island_heading_correction(body, body_text):
        raise OutOfScopeCorrection("The correction only rewords the island supply heading.")
    if correction and is_calculation_parameter_correction(body, body_text):
        raise OutOfScopeCorrection("The correction only changes a calculation parameter.")
    amendments = tariff_amendments(body) if correction else []
    replaces_table = correction and "tabla del articulo primero se sustituye" in body_text
    if amendments and replaces_table:
        raise BoeError("The correction combines tariff amendments with a table replacement.")
    tariffs = None
    if legacy_erratum:
        if "orden itc/2857/2008" not in body_text or "debidamente rectificado" not in body_text:
            raise BoeError("The historic erratum does not identify the replaced tariff annex.")
        valid_from = date(2008, 10, 12)
    elif legacy_order and (start := ORDER_EFFECTIVE.search(heading)):
        valid_from = fiscal_date(start)
    elif amendments or replaces_table:
        reference = next(iter(related))
        if original is None:
            raise TariffReferenceRequired(reference)
        if (
            original.source.boe_id != reference
            or original.source.published_on > candidate.published_on
        ):
            raise BoeError("The original tariff does not match the correction.")
        valid_from = original.effective_from
        if amendments:
            tariffs = apply_tariff_amendments(original, amendments)
    else:
        valid_from = effective_date(body_text, candidate.published_on)
    regional = parse_island_tariffs(body, candidate.boe_id, original)
    insular_reference = any(
        ISLAND_TARIFF_SECTION.search(paragraph)
        and re.search(r"seran los indicados en el apartado primero\.", paragraph)
        for element in body.findall("p")
        if (paragraph := plain(node_text(element)))
    )
    source_id = candidate.boe_id if insular_reference else None
    continues_id = None
    additional = []
    if (continuation := CONTINUITY.search(heading)) is not None:
        previous = fiscal_date(continuation)
        if previous >= resolved_on:
            raise BoeError("A tariff continuation must reference an earlier resolution.")
        if not insular_reference and not regional:
            raise OutOfScopeCorrection("The publication only continues the existing tariffs.")
        if insular_reference:
            if continued is None:
                raise UnchangedTariffs(valid_from, previous)
            if continued.source.resolution_date != previous or not continued.tariffs:
                raise BoeError("The continued tariff does not match the referenced resolution.")
            continues_id = continued.source.boe_id
            additional = [
                PublishedTariffAmount(
                    label=rate.tariff,
                    fixed=rate.fixed,
                    variable_cents=rate.variable_cents,
                    consumption_band=rate.consumption_band,
                )
                for rate in continued.tariffs
            ]
            rows = [
                row
                for table, scope in table_scopes(body).items()
                if scope == "natural_additional"
                for row in tariff_rows(table)
                if (match := TARIFF_ROW.match(row[0]))
                and match[1].startswith("TUR.")
                and int(match[2]) > 3
            ]
            additional.extend(additional_tariff_rates(rows, []))
        tariffs = []
    elif tariffs is None:
        tariffs = parse_tariff_table(body, valid_from)
        additional = additional_tariff_rates(natural_tariff_rows(body), tariffs)
    elif original is not None:
        additional = original.additional_tariffs
    return Publication(
        source=Source(
            boe_id=candidate.boe_id,
            title=title,
            published_on=candidate.published_on,
            resolution_date=resolved_on,
            html_url=candidate.html_url,
            xml_url=candidate.xml_url,
        ),
        effective_from=valid_from,
        effective_until=original.effective_until if original else None,
        tariffs=tariffs,
        additional_tariffs=additional,
        continues_boe_id=continues_id,
        insular_rate_source=source_id,
        corrects=next(iter(related)) if correction else None,
        island_tariffs=regional,
    )


class BoeClient:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.continued_evidence: dict[str, Evidence] = {}

    def _get(self, url: str, accept: str, *, allow_missing: bool = False) -> bytes | None:
        for attempt in range(3):
            try:
                with self.client.stream("GET", url, headers={"Accept": accept}) as response:
                    if response.status_code == 404 and allow_missing:
                        return None
                    response.raise_for_status()
                    result = bytearray()
                    for chunk in response.iter_bytes(chunk_size=64 * 1024):
                        result.extend(chunk)
                        if len(result) > CAP_BYTES:
                            raise BoeError("The BOE response exceeded the allowed size.")
                    return bytes(result)
            except httpx.HTTPStatusError as error:
                status = error.response.status_code
                if attempt == 2 or (status < 500 and status != 429):
                    raise BoeError(f"The BOE returned HTTP {status}.") from None
            except httpx.RequestError:
                if attempt == 2:
                    raise BoeError("The BOE request failed after retrying.") from None
            sleep(0.5 * 2**attempt)
        raise AssertionError("The BOE retry loop must return or raise.")

    def summary(
        self, day: date, select_candidate: Callable[[str, str], bool] = is_candidate
    ) -> list[Candidate] | None:
        url = f"{BOE}/datosabiertos/api/boe/sumario/{day:%Y%m%d}"
        data = self._get(url, "application/xml", allow_missing=True)
        return None if data is None else parse_summary(data, day, select_candidate)

    def document_xml(self, candidate: Candidate) -> bytes:
        data = self._get(candidate.xml_url, "application/xml")
        assert data is not None
        return data

    def evidence(
        self,
        candidate: Candidate,
        xml: bytes | None = None,
        *,
        visited: frozenset[str] = frozenset(),
    ) -> Evidence | None:
        if candidate.boe_id in visited:
            raise BoeError("BOE corrections form a circular reference.")
        if xml is None:
            xml = self._get(candidate.xml_url, "application/xml")
        assert xml is not None
        try:
            publication = parse_publication(candidate, xml)
        except OutOfScopeCorrection:
            return None
        except UnchangedTariffs as continuation:
            reference = self.find_continued_evidence(
                continuation.previous_resolution,
                candidate.published_on,
                visited | {candidate.boe_id},
            )
            publication = parse_publication(candidate, xml, continued=reference.publication)
        except TariffReferenceRequired as required_reference:
            original = self.referenced_evidence(
                required_reference.boe_id, visited=visited | {candidate.boe_id}
            )
            publication = parse_publication(candidate, xml, original.publication)
        return Evidence(publication, xml)

    def find_continued_evidence(
        self,
        resolved_on: date,
        before: date,
        visited: frozenset[str],
    ) -> Evidence:
        day = resolved_on
        while day < before:
            for candidate in self.summary(day) or []:
                if candidate.boe_id in visited:
                    continue
                xml = self._get(candidate.xml_url, "application/xml")
                assert xml is not None
                stamp = parse_xml(xml).findtext("metadatos/fecha_disposicion")
                if stamp != resolved_on.strftime("%Y%m%d"):
                    continue
                evidence = self.evidence(candidate, xml, visited=visited)
                if evidence is not None and evidence.publication.tariffs:
                    self.continued_evidence[candidate.boe_id] = evidence
                    return evidence
            day += timedelta(days=1)
        raise BoeError("The referenced tariff resolution could not be located.")

    def referenced_evidence(
        self, boe_id: str, *, visited: frozenset[str] = frozenset()
    ) -> Evidence:
        if not BOE_ID.fullmatch(boe_id):
            raise BoeError("A correction has an invalid BOE reference.")
        xml_url = f"{BOE}/diario_boe/xml.php?id={boe_id}"
        xml = self._get(xml_url, "application/xml")
        assert xml is not None
        metadata = parse_xml(xml).find("metadatos")
        if metadata is None:
            raise BoeError("The referenced BOE document has no metadata.")
        day = date.fromisoformat(required(metadata, "fecha_publicacion"))
        candidates = self.summary(day) or []
        for candidate in candidates:
            if (
                candidate.boe_id == boe_id
                and (result := self.evidence(candidate, xml, visited=visited)) is not None
            ):
                return result
        raise BoeError("The referenced tariff is missing from the official summary.")


def ingest(
    database: Database,
    boe: BoeClient,
    last_day: date,
    stopped: Event | None = None,
) -> bool:
    with database.lock("boe", 0) as lock:
        if lock is None:
            return False
        scanned = database.scanned(BOE_START, last_day)
        known_ids = {pub.source.boe_id for pub in database.publications()}
        day = BOE_START
        recent = last_day - timedelta(days=2)
        while day <= last_day:
            if stopped is not None and stopped.is_set():
                return False
            if (day not in scanned or day >= recent) and not scan_day(
                database, boe, day, known_ids
            ):
                return False
            day += timedelta(days=1)
        database.complete_sync(last_day)
        return True


def backfill(database: Database, boe: BoeClient, since: date, last_day: date) -> bool:
    if not HISTORY_START <= since <= last_day:
        raise ValueError(f"Choose a date from {HISTORY_START} through {last_day}.")
    with database.lock("backfill", 0) as lock:
        if lock is None:
            LOG.error("A backfill is already running for this database.")
            return False
        return scan_history(database, boe, since, last_day)


def scan_history(database: Database, boe: BoeClient, since: date, last_day: date) -> bool:
    scanned = database.scanned(HISTORY_START, last_day)
    publications = database.publications()
    known_ids = {pub.source.boe_id for pub in publications}
    anchor_date = max(since, FIRST_MARKET_PRICES)
    has_anchor = any(pub.tariffs and pub.effective_from <= anchor_date for pub in publications)
    batch: list[Scan] = []
    day = last_day
    while day >= HISTORY_START and (day >= since or not has_anchor):
        if day not in scanned:
            scan = collect_scan(database, boe, day, known_ids)
            if scan is None:
                save_batch(database, batch)
                return False
            batch.append(scan)
            has_anchor |= any(
                item.publication.tariffs and item.publication.effective_from <= anchor_date
                for item in scan.evidence
            )
            known_ids.update(item.publication.source.boe_id for item in scan.evidence)
            if scan.evidence or len(batch) == BACKFILL_BATCH:
                if not save_batch(database, batch):
                    return False
                LOG.info("Historical scans saved through %s (target %s).", day, since)
                batch.clear()
        day -= timedelta(days=1)

    if not save_batch(database, batch):
        return False
    if not has_anchor:
        database.record_failure(since, "document", None, "No tariff covers the requested date.")
        return False
    database.complete_sync(last_day)
    return True


def save_batch(database: Database, batch: list[Scan]) -> bool:
    if not batch:
        return True
    day = batch[-1].day
    try:
        database.save_scans(batch)
    except PublicationConflict as error:
        database.record_failure(day, "activation", None, str(error))
        return False
    except SQLAlchemyError, MigrationError, OSError:
        database.record_failure(day, "activation", None, "The BOE migration could not be applied.")
        return False
    return True


def scan_day(database: Database, boe: BoeClient, day: date, known_ids: set[str]) -> bool:
    scan = collect_scan(database, boe, day, known_ids)
    if scan is None or not save_batch(database, [scan]):
        return False
    known_ids.update(item.publication.source.boe_id for item in scan.evidence)
    return True


def collect_scan(database: Database, boe: BoeClient, day: date, known_ids: set[str]) -> Scan | None:
    boe_id = None
    phase = "summary"
    try:
        candidates = boe.summary(day)
        entries: dict[str, Evidence] = {}
        for candidate in candidates or []:
            boe_id = candidate.boe_id
            if boe_id in known_ids or boe_id in entries:
                continue
            phase = "document"
            if (item := boe.evidence(candidate)) is not None:
                retain_evidence(boe, item, known_ids, entries, set())
        return Scan(day, candidates is not None, list(entries.values()))
    except BoeError as error:
        database.record_failure(day, phase, boe_id, str(error))
    except ValueError:
        database.record_failure(day, phase, boe_id, "The BOE values could not be validated.")
    return None


def retain_evidence(
    boe: BoeClient,
    item: Evidence,
    known_ids: set[str],
    entries: dict[str, Evidence],
    visiting: set[str],
) -> None:
    publication = item.publication
    boe_id = publication.source.boe_id
    if boe_id in visiting:
        raise BoeError("BOE corrections form a circular reference.")
    for reference in (
        publication.corrects,
        publication.continues_boe_id,
        publication.insular_rate_source,
    ):
        if not reference or reference == boe_id or reference in known_ids or reference in entries:
            continue
        referenced = boe.continued_evidence.get(reference) or boe.referenced_evidence(reference)
        retain_evidence(boe, referenced, known_ids, entries, visiting | {boe_id})
    entries[boe_id] = item

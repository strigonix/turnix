import re
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from xml.etree.ElementTree import Element

from turnix.boe import (
    MONTHS,
    BoeError,
    Candidate,
    fiscal_date,
    node_text,
    parse_xml,
    plain,
    required,
)
from turnix.fiscal_indices import FiscalIndexPending, IndexObservation
from turnix.fiscal_rules import FiscalMeasure, FiscalPublication
from turnix.models import TaxRate, TaxUse
from turnix.taxes import FiscalRule

VAT = "impuesto sobre el valor anadido"
EXCISE = "impuesto sobre hidrocarburos"
GAS = r"\bgas natural\b"
NUMBER = r"(\d+(?:[,.]\d+)?)"
DAY = r"(\d{1,2}) de ([a-z]+) de (\d{4})"
START = re.compile(rf"(?:con efectos desde|desde|a partir de(?:l)?) (?:(?:el )?dia |el )?{DAY}")
END = re.compile(rf"(?:hasta|al) (?:(?:el )?dia |el )?{DAY}")
PERCENT = rf"{NUMBER}\s*(?:por (?:ciento|100)|%)"
VAT_GENERAL = re.compile(rf"el impuesto se exigira al tipo del {PERCENT}")
VAT_TEMPORARY = re.compile(
    rf"se aplicara el tipo del {PERCENT} del {VAT} a las entregas, "
    rf"importaciones y adquisiciones intracomunitarias de gas natural"
)
EPIGRAPH = re.compile(
    rf"^epigrafe (1\.9|1\.10(?:\.[12])?)\.? gas natural[^:]*: "
    rf"{NUMBER} euros? por gigajulio\b"
)
PROFESSIONAL = re.compile(
    rf"tipo reducido de {NUMBER} euros? por gigajulio para el gas natural destinado "
    r"a usos con fines profesionales"
)
LEGISLATION = re.compile(
    r"^(?:ley|real decreto-ley|decreto-ley|real decreto legislativo|"
    r"correccion de errores de (?:la ley|el real decreto-ley|el decreto-ley))\b"
)
FISCAL_TITLE = re.compile(
    r"fiscal|tributari|impuesto|presupuestos|energi|gas|hidrocarburos|"
    r"crisis|consecuencias economicas|medidas urgentes|garantizar la estabilidad"
)
IGIC = "impuesto general indirecto canario"
IGIC_REDUCED = re.compile(rf"tipo (?:de gravamen |impositivo )?reducido del {PERCENT}")
IGIC_ENERGY = "produccion, transporte y distribucion de energia electrica, gas"
PROVISION = re.compile(
    r"^(?:articulo (?:\d|primero[.:]|segundo[.:]|tercero[.:]|cuarto[.:]|quinto[.:]|"
    r"sexto[.:]|septimo[.:]|octavo[.:]|noveno[.:]|decimo[.:])|"
    r"disposicion (?:adicional|transitoria|derogatoria|final) )"
)
MONTH = r"([a-z]+)"
MONTH_WINDOW = re.compile(rf"(?:en|durante) el mes de {MONTH} de (\d{{4}})")
GAS_INDEX = re.compile(
    rf"en el mes de {MONTH} de (\d{{4}}) el ipc de la subclase 04\.5\.2\.1 "
    rf"gas natural (no )?supera en mas de un {PERCENT}"
)
GAS_EARLY_END = re.compile(
    rf"si en el mes de {MONTH} la variacion del ipc del gas no supera en mas de un "
    rf"{PERCENT}.*dejara de aplicarse en el mes de {MONTH}"
)
VAT_SUPPLY_LIST = re.compile(
    rf"se aplicara el tipo del {PERCENT} del {VAT} a las entregas, "
    r"importaciones y adquisiciones intracomunitarias de:$"
)
GAS_SUPPLY_ITEM = re.compile(r"^[a-z]\) gas natural(?:[.,]|$)")
RATE_OVERRIDE = re.compile(rf"tipo sera de {NUMBER} euros? por gigajulio\b")
SECTION_MARKERS = {"articulo", "adicional", "transitoria", "derogatoria", "final"}


def is_fiscal_candidate(title: str, _: str = "") -> bool:
    normalized = plain(title)
    return bool(LEGISLATION.search(normalized) and FISCAL_TITLE.search(normalized))


def xml_day(value: str) -> date:
    return datetime.strptime(value, "%Y%m%d").date()


def operative_sections(body: Element) -> Iterator[list[str]]:
    inside = False
    section: list[str] = []
    for node in body:
        text = plain(node_text(node)).strip("«»")
        style = node.get("class", "").lower()
        tagged_heading = style == "articulo" and text.startswith("[precepto]")
        historical_heading = style in {"parrafo", "rvc_articulo"} and re.match(
            r"articulo [a-z]+[.:]", text
        )
        if tagged_heading or (
            (
                style in SECTION_MARKERS
                or style.endswith("_articulo")
                and style.startswith("rbf_")
                or historical_heading
            )
            and PROVISION.match(text)
        ):
            if section:
                yield section
            section = [text.removeprefix("[precepto]").strip()]
            inside = True
        elif inside and text:
            if style == "rbm_metido_normal":
                section.extend(
                    plain(line).strip("«»")
                    for line in "".join(node.itertext()).splitlines()
                    if line.strip()
                )
            else:
                section.append(text)
    if section:
        yield section


def make_measure(
    name: str,
    rate: str,
    start: date,
    end: date,
    source: str,
    *,
    use: TaxUse | None = None,
    reference: str | None = None,
    temporary: bool = False,
) -> FiscalMeasure:
    decimal = Decimal(rate.replace(",", "."))
    if start >= end or decimal < 0 or (use is None and decimal > 100):
        raise BoeError("The fiscal rate or validity is outside the supported range.")
    return FiscalMeasure(
        temporary=temporary,
        rule=FiscalRule(
            regime="canary" if name == "igic" else "state",
            tax_use=use,
            tax=TaxRate.model_validate(
                {
                    "name": name,
                    "unit": "percent" if use is None else "EUR/GJ",
                    "rate": decimal,
                    "basis": "tariff_plus_excise" if use is None else "energy",
                    "valid_from": start,
                    "valid_until": end,
                    "sources": [source],
                    "reference": reference,
                }
            ),
        ),
    )


def parse_fiscal_document(
    candidate: Candidate,
    xml: bytes,
    cpi: Callable[[date], Decimal] | None = None,
    canary_cpi: Callable[[date], Decimal] | None = None,
) -> FiscalPublication | None:
    root = parse_xml(xml)
    if (
        root.tag != "documento"
        or required(root, "metadatos/identificador") != candidate.boe_id
        or xml_day(required(root, "metadatos/fecha_publicacion")) != candidate.published_on
    ):
        raise BoeError("The BOE fiscal XML does not match its summary.")
    body = root.find("texto")
    if body is None:
        raise BoeError("The BOE fiscal XML has no operative text.")

    effective = root.findtext("metadatos/fecha_vigencia")
    default_start = xml_day(effective) if effective else None
    indices: dict[date, Decimal] = {}

    def observe(month: date) -> Decimal:
        if cpi is None:
            raise FiscalIndexPending(f"The official gas CPI for {month:%Y-%m} is needed.")
        if month not in indices:
            indices[month] = cpi(month)
        return indices[month]

    measures: list[FiscalMeasure] = []
    regional_indices: list[IndexObservation] = []
    unresolved = False
    if plain(required(root, "metadatos/titulo")).startswith("correccion de errores"):
        correction = plain(node_text(body))
        if (
            re.search(GAS, correction)
            and any(tax in correction for tax in (VAT, EXCISE, IGIC))
            and re.search(r"debe decir|debe figurar|deben decir", correction)
        ):
            raise BoeError("The BOE correction must be checked against the original tax measure.")
        return None

    for section in operative_sections(body):
        if canary_cpi is not None and IGIC in section[0] and "productos energeticos" in section[0]:
            from turnix.fiscal_canary import canary_measures

            found, regional = canary_measures(
                " ".join(section[1:]), default_start, candidate.html_url, canary_cpi
            )
            if found:
                measures.extend(found)
                regional_indices.extend(regional)
                continue
        found, relevant = parse_section(section, default_start, candidate.html_url, observe)
        measures.extend(found)
        unresolved |= relevant and not found

    if unresolved:
        raise BoeError("An operative gas tax provision requires interpretation before activation.")
    if not measures:
        return None
    return FiscalPublication(
        boe_id=candidate.boe_id,
        title=required(root, "metadatos/titulo"),
        published_on=candidate.published_on,
        html_url=candidate.html_url,
        xml_url=candidate.xml_url,
        measures=measures,
        indices=[
            *regional_indices,
            *[
                IndexObservation(month=month, variation=value)
                for month, value in sorted(indices.items())
            ],
        ],
    )


def parse_section(
    section: list[str],
    default_start: date | None,
    source: str,
    observe: Callable[[date], Decimal],
) -> tuple[list[FiscalMeasure], bool]:
    heading = section[0]
    text = " ".join(section)
    found: list[FiscalMeasure] = []
    if (
        VAT in text
        and re.search(r"modifica(?:ra)? (?:el apartado uno del )?articulo 90", text)
        and (amount := VAT_GENERAL.search(text))
        and (start := START.search(text))
    ):
        return [make_measure("vat", amount[1], fiscal_date(start), date.max, source)], True

    if window := MONTH_WINDOW.search(heading):
        month_start = date(int(window[2]), MONTHS.index(window[1]) + 1, 1)
        month_end = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
        if VAT in heading:
            return monthly_vat(section, month_start, month_end, source, observe)
        if EXCISE in heading:
            measures = excise_measures(section, month_start, source, until=month_end)
            return monthly_excise(section, measures, observe), bool(measures)

    if VAT in heading and (listed := listed_gas_vat(section, default_start, source, observe)):
        return [listed], True

    for paragraph in section:
        if amount := VAT_TEMPORARY.search(paragraph):
            start, end = START.search(paragraph), END.search(paragraph)
            if (
                start is None
                or end is None
                or re.search(r"siempre que|a condicion|excepto|exclusivamente", paragraph)
            ):
                raise BoeError("The temporary VAT provision has unsupported effective conditions.")
            found.append(
                make_measure(
                    "vat",
                    amount[1],
                    fiscal_date(start),
                    fiscal_date(end) + timedelta(days=1),
                    source,
                    temporary=True,
                )
            )

    if default_start is not None and (
        EXCISE in heading or "impuestos especiales" in heading or "ley 38/1992" in text
    ):
        start = START.search(section[1]) if len(section) > 1 else None
        clauses = excise_measures(section, fiscal_date(start) if start else default_start, source)
        if clauses:
            if (bound := END.search(section[1])) and (
                start or "desde la entrada en vigor" in section[1]
            ):
                if any("ipc" in item and "carburantes" not in item for item in section):
                    return [], True
                # The fuel-price clause does not change the non-fuel gas rates.
                until = fiscal_date(bound) + timedelta(days=1)
                found.extend(
                    excise_measures(
                        section, fiscal_date(start) if start else default_start, source, until=until
                    )
                )
            elif "vigencia indefinida" not in section[1] and (
                END.search(text) or re.search(r"aplicables? en el mes|ipc|durante el mes", text)
            ):
                return [], True
            else:
                found.extend(clauses)

    if (
        default_start is not None
        and IGIC_ENERGY in text
        and (igic := IGIC_REDUCED.search(text if IGIC in heading else heading))
    ):
        found.append(make_measure("igic", igic[1], default_start, date.max, source))

    gas_vat = VAT in heading and (
        bool(re.search(GAS, heading))
        or ("productos energeticos" in heading and bool(re.search(GAS, text)))
    )
    gas_excise = (EXCISE in heading or "impuestos especiales" in heading) and bool(
        re.search(r"epigrafe 1\.10(?:\.[12])?\.? gas natural", text)
    )
    relevant = bool(
        gas_vat
        or gas_excise
        or (
            IGIC in heading
            and any(
                re.search(r"\b(?:gas natural|el gas)\b", paragraph)
                and not re.search(
                    r"vehicular|vehiculos destinados al transporte|provision de acceso",
                    paragraph,
                )
                for paragraph in section[1:]
            )
        )
        or (
            "impuesto sobre la produccion, los servicios y la importacion" in heading
            and re.search(GAS, text)
            and "tipo" in text
        )
    )
    return found, relevant


def excise_measures(
    section: list[str], start: date, source: str, *, until: date = date.max
) -> list[FiscalMeasure]:
    rates: dict[str, str] = {}
    for paragraph in section:
        if match := EPIGRAPH.match(paragraph):
            rates[match[1]] = match[2]
        elif "1.10" in rates and (match := PROFESSIONAL.search(paragraph)):
            rates["1.10.2"] = match[1]
    if rates.get("1.10") == "0" and "1.10.2" not in rates:
        rates["1.10.2"] = "0"
    uses = {
        "1.9": TaxUse.GENERAL,
        "1.10": TaxUse.NON_FUEL,
        "1.10.1": TaxUse.NON_FUEL,
        "1.10.2": TaxUse.PROFESSIONAL,
    }
    return [
        make_measure(
            "hydrocarbon_excise",
            rate,
            start,
            until,
            source,
            use=uses[reference],
            temporary=until != date.max,
            reference="1.10" if reference == "1.10.2" and rate == "0" else reference,
        )
        for reference, rate in rates.items()
    ]


def conditions_apply(paragraph: str, observe: Callable[[date], Decimal]) -> bool:
    conditions = list(GAS_INDEX.finditer(paragraph))
    if not conditions or len(conditions) != paragraph.count("04.5.2.1"):
        raise BoeError("The gas CPI condition has an unsupported form.")
    result = True
    for condition in conditions:
        month = date(int(condition[2]), MONTHS.index(condition[1]) + 1, 1)
        above = observe(month) > Decimal(condition[4].replace(",", "."))
        result &= above != bool(condition[3])
    return result


def monthly_vat(
    section: list[str],
    start: date,
    end: date,
    source: str,
    observe: Callable[[date], Decimal],
) -> tuple[list[FiscalMeasure], bool]:
    found = []
    for paragraph in section:
        if amount := VAT_TEMPORARY.search(paragraph):
            if "04.5.2.1" in paragraph:
                applies = conditions_apply(paragraph, observe)
            elif re.search(r"si |cuando |segun |siempre que|a condicion", paragraph):
                raise BoeError("The monthly gas VAT provision has unsupported conditions.")
            else:
                applies = True
            if applies:
                found.append(make_measure("vat", amount[1], start, end, source, temporary=True))
        elif "04.5.2.1" in paragraph:
            raise BoeError("A monthly gas VAT provision requires interpretation.")
    return found, False


def monthly_excise(
    section: list[str], measures: list[FiscalMeasure], observe: Callable[[date], Decimal]
) -> list[FiscalMeasure]:
    active: set[Decimal] = set()
    for paragraph in section:
        if "04.5.2.1" in paragraph:
            amount = RATE_OVERRIDE.search(paragraph)
            if amount is None:
                raise BoeError("A monthly gas excise provision requires interpretation.")
            if conditions_apply(paragraph, observe):
                active.add(Decimal(amount[1].replace(",", ".")))
    if len(active) > 1:
        raise BoeError("The gas excise CPI conditions resulted in conflicting amounts.")
    if not active:
        return measures
    rate = next(iter(active))
    for measure in measures:
        if measure.rule.tax_use == TaxUse.NON_FUEL:
            measure.rule.tax.rate = rate
            return measures
    raise BoeError("The monthly gas excise provision has no matching tax profile.")


def listed_gas_vat(
    section: list[str],
    default_start: date | None,
    source: str,
    observe: Callable[[date], Decimal],
) -> FiscalMeasure | None:
    gas = next((i for i, row in enumerate(section) if GAS_SUPPLY_ITEM.match(row)), None)
    if gas is None:
        return None
    terms = next(
        ((row, matched[1]) for row in section[:gas] if (matched := VAT_SUPPLY_LIST.search(row))),
        None,
    )
    if terms is None:
        return None
    clause, rate = terms
    explicit_start, bound = START.search(clause), END.search(clause)
    start = fiscal_date(explicit_start) if explicit_start else default_start
    if (
        start is None
        or bound is None
        or (explicit_start is None and "desde la entrada en vigor" not in clause)
    ):
        raise BoeError("The listed gas VAT provision has unsupported dates.")
    end = fiscal_date(bound) + timedelta(days=1)
    for paragraph in section[gas + 1 :]:
        if re.match(r"^[a-z]\)", paragraph):
            break
        if not (early := GAS_EARLY_END.search(paragraph)):
            if re.search(r"ipc|siempre que|a condicion", paragraph):
                raise BoeError("The gas VAT expiry condition has an unsupported form.")
            continue
        month = date(start.year, MONTHS.index(early[1]) + 1, 1)
        limit = date(start.year, MONTHS.index(early[3]) + 1, 1)
        if observe(month) <= Decimal(early[2].replace(",", ".")):
            end = min(end, limit)
    return make_measure("vat", rate, start, end, source, temporary=True)

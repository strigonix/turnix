from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from turnix.models import GrossStatus, TaxProfile, TaxRate, TaxUse, Territory

VAT_LAW = "https://www.boe.es/buscar/act.php?id=BOE-A-1992-28740"
EXCISE_LAW = "https://www.boe.es/buscar/act.php?id=BOE-A-1992-28741"
VAT_2010_LAW = "https://www.boe.es/eli/es/l/2009/12/23/26"
VAT_2012_LAW = "https://www.boe.es/eli/es/rdl/2012/07/13/20"
VAT_2022_LAW = "https://www.boe.es/eli/es/rdl/2022/09/20/17"
VAT_2023_EXTENSION = "https://www.boe.es/eli/es/rdl/2022/12/27/20"
VAT_2024_LAW = "https://www.boe.es/eli/es/rdl/2023/12/27/8"
EXCISE_2013_LAW = "https://www.boe.es/eli/es/l/2012/12/27/15"
EXCISE_2013_SPLIT_LAW = "https://www.boe.es/eli/es/l/2013/10/29/16"
CANARY_IGIC_LAW = "https://www.boe.es/eli/es-cn/l/2012/06/25/4"
CANARY_IGIC_ORIGINAL = "https://www.boe.es/eli/es/rdl/1993/05/21/7"
MARCH_LAW = "https://www.boe.es/eli/es/rdl/2026/03/20/7"
JUNE_LAW = "https://www.boe.es/eli/es/rdl/2026/06/29/18"
SEPTEMBER_LAW = "https://www.boe.es/eli/es/rdl/2026/09/29/25"
INE_CPI = "https://www.ine.es/consul/serie.do?s=IPC291842"
CANARY_LAW = "https://www.boe.es/buscar/act.php?id=BOC-j-2025-90249"
CANARY_APRIL = "https://www.boe.es/diario_boe/txt.php?id=BOE-A-2026-12302"
CANARY_JULY = "https://www.gobiernodecanarias.org/boc/2026/131/pda/2280.html"
CANARY_OCTOBER = "https://www.gobiernodecanarias.org/boc/2026/196/3375.html"
CANARY_NOVEMBER = (
    "https://www3.gobiernodecanarias.org/tributos/atc/avisos-y-novedades?ida=132311518&prnt=936"
)

CANARY_GUIDANCE = "https://www3.gobiernodecanarias.org/tributos/atc/medidas-tributarias-por-la-crisis-en-oriente-medio"
CANARY_DECEMBER = (
    "https://www3.gobiernodecanarias.org/tributos/atc/avisos-y-novedades?ida=136410415&prnt=936"
)

JAN = date(2026, 1, 1)
MAR = date(2026, 3, 22)
JUL = date(2026, 7, 1)
AUG = date(2026, 8, 1)
SEP = date(2026, 9, 1)
OCT = date(2026, 10, 1)
NOV = date(2026, 11, 1)
DEC = date(2026, 12, 1)
NEXT_YEAR = date(2027, 1, 1)
GJ_PER_KWH = Decimal("0.0036")
HISTORY_START = date(2008, 7, 1)
VAT_2010 = date(2010, 7, 1)
VAT_2012 = date(2012, 9, 1)
EXCISE_START = date(2013, 1, 1)
VAT_2022 = date(2022, 10, 1)
VAT_2024 = date(2024, 1, 1)
VAT_2024_RETURN = date(2024, 4, 1)
CANARY_2012 = date(2012, 7, 1)


@dataclass(frozen=True, slots=True)
class StateWindow:
    start: date
    end: date
    vat: str
    non_fuel_excise: str
    source: str
    cpi_condition: bool = False
    general_excise: str = "1.15"
    professional_excise: str = "0.15"
    vat_source: str = VAT_LAW
    additional_vat_sources: tuple[str, ...] = ()


# Confirmed monthly INE annual variations used by RDL 18/2026 and 25/2026:
# June 0.8%, July 4.1%, September 4.3%, October 5.3%. All are below the threshold.
STATE_WINDOWS = (
    StateWindow(JAN, MAR, "21", "0.65", EXCISE_LAW),
    StateWindow(MAR, JUL, "10", "0.30", MARCH_LAW),
    StateWindow(JUL, AUG, "21", "0.39", JUNE_LAW),
    StateWindow(AUG, SEP, "21", "0.48", JUNE_LAW, True),
    StateWindow(SEP, OCT, "21", "0.56", JUNE_LAW, True),
    StateWindow(OCT, NOV, "21", "0.65", SEPTEMBER_LAW),
    StateWindow(NOV, DEC, "21", "0.65", SEPTEMBER_LAW, True),
    StateWindow(DEC, NEXT_YEAR, "21", "0.65", SEPTEMBER_LAW, True),
)

HISTORICAL_STATE_WINDOWS = (
    StateWindow(
        HISTORY_START,
        VAT_2010,
        "16",
        "0",
        EXCISE_LAW,
        general_excise="0",
        professional_excise="0",
        vat_source=VAT_LAW,
    ),
    StateWindow(
        VAT_2010,
        VAT_2012,
        "18",
        "0",
        EXCISE_LAW,
        general_excise="0",
        professional_excise="0",
        vat_source=VAT_2010_LAW,
    ),
    StateWindow(
        VAT_2012,
        EXCISE_START,
        "21",
        "0",
        EXCISE_LAW,
        general_excise="0",
        professional_excise="0",
        vat_source=VAT_2012_LAW,
    ),
    StateWindow(
        EXCISE_START,
        VAT_2022,
        "21",
        "0.65",
        EXCISE_2013_LAW,
        vat_source=VAT_2012_LAW,
    ),
    StateWindow(
        VAT_2022,
        VAT_2024,
        "5",
        "0.65",
        EXCISE_2013_SPLIT_LAW,
        vat_source=VAT_2022_LAW,
        additional_vat_sources=(VAT_2023_EXTENSION,),
    ),
    StateWindow(
        VAT_2024,
        VAT_2024_RETURN,
        "10",
        "0.65",
        EXCISE_2013_SPLIT_LAW,
        vat_source=VAT_2024_LAW,
    ),
    StateWindow(
        VAT_2024_RETURN,
        JAN,
        "21",
        "0.65",
        EXCISE_2013_SPLIT_LAW,
        vat_source=VAT_LAW,
    ),
)


def territory_for(province: str) -> Territory:
    match province:
        case "07":
            return Territory.BALEARIC_ISLANDS
        case "35" | "38":
            return Territory.CANARY_ISLANDS
        case "51":
            return Territory.CEUTA
        case "52":
            return Territory.MELILLA
        case _:
            return Territory.MAINLAND


CANARY_WINDOWS = (
    (JAN, date(2026, 4, 8), "1", [CANARY_LAW]),
    (date(2026, 4, 8), JUL, "0", [CANARY_APRIL, CANARY_GUIDANCE]),
    (JUL, OCT, "0", [CANARY_JULY, CANARY_GUIDANCE]),
    (OCT, NOV, "0", [CANARY_OCTOBER]),
    (NOV, DEC, "0", [CANARY_OCTOBER, CANARY_NOVEMBER]),
    (DEC, NEXT_YEAR, "0", [CANARY_OCTOBER, CANARY_DECEMBER]),
)

HISTORICAL_CANARY_WINDOWS = (
    (HISTORY_START, CANARY_2012, "2", [CANARY_IGIC_ORIGINAL]),
    (CANARY_2012, JAN, "3", [CANARY_IGIC_LAW]),
)


class FiscalRule(BaseModel):
    regime: Literal["state", "canary"]
    tax_use: TaxUse | None = None
    tax: TaxRate


def catalog_v1() -> tuple[FiscalRule, ...]:
    rules = []
    for window in STATE_WINDOWS:
        cpi = [INE_CPI] if window.cpi_condition else []
        rules.append(
            FiscalRule(
                regime="state",
                tax=TaxRate(
                    name="vat",
                    unit="percent",
                    rate=Decimal(window.vat),
                    basis="tariff_plus_excise",
                    valid_from=window.start,
                    valid_until=window.end,
                    sources=[
                        VAT_LAW + "#a78",
                        VAT_LAW + "#a90",
                        window.vat_source,
                        window.source,
                        *cpi,
                    ],
                ),
            )
        )
        for use, reference, rate in (
            (TaxUse.GENERAL, "1.9", window.general_excise),
            (TaxUse.NON_FUEL, "1.10.1", window.non_fuel_excise),
            (TaxUse.PROFESSIONAL, "1.10.2", window.professional_excise),
        ):
            sources = [EXCISE_LAW + "#a50", window.source]
            if use == TaxUse.NON_FUEL:
                sources.extend(cpi)
            rules.append(
                FiscalRule(
                    regime="state",
                    tax_use=use,
                    tax=TaxRate(
                        name="hydrocarbon_excise",
                        unit="EUR/GJ",
                        rate=Decimal(rate),
                        basis="energy",
                        valid_from=window.start,
                        valid_until=window.end,
                        sources=list(dict.fromkeys(sources)),
                        reference=reference,
                    ),
                )
            )
    for start, end, rate, sources in CANARY_WINDOWS:
        rules.append(
            FiscalRule(
                regime="canary",
                tax=TaxRate(
                    name="igic",
                    unit="percent",
                    rate=Decimal(rate),
                    basis="tariff_plus_excise",
                    valid_from=start,
                    valid_until=end,
                    sources=[*sources, EXCISE_LAW + "#a3"],
                ),
            )
        )
    return tuple(rules)


def historical_catalog() -> tuple[FiscalRule, ...]:
    rules: list[FiscalRule] = []
    for window in HISTORICAL_STATE_WINDOWS:
        rules.append(
            FiscalRule(
                regime="state",
                tax=TaxRate(
                    name="vat",
                    unit="percent",
                    rate=Decimal(window.vat),
                    basis="tariff_plus_excise",
                    valid_from=window.start,
                    valid_until=window.end,
                    sources=[
                        VAT_LAW + "#a78",
                        VAT_LAW + "#a90",
                        window.vat_source,
                        *window.additional_vat_sources,
                    ],
                ),
            )
        )
        for use, reference, rate in (
            (TaxUse.GENERAL, "1.9", window.general_excise),
            (TaxUse.NON_FUEL, "1.10.1", window.non_fuel_excise),
            (TaxUse.PROFESSIONAL, "1.10.2", window.professional_excise),
        ):
            rules.append(
                FiscalRule(
                    regime="state",
                    tax_use=use,
                    tax=TaxRate(
                        name="hydrocarbon_excise",
                        unit="EUR/GJ",
                        rate=Decimal(rate),
                        basis="energy",
                        valid_from=window.start,
                        valid_until=window.end,
                        sources=[EXCISE_LAW + "#a50", window.source],
                        reference=reference,
                    ),
                )
            )
    for start, end, rate, sources in HISTORICAL_CANARY_WINDOWS:
        rules.append(
            FiscalRule(
                regime="canary",
                tax=TaxRate(
                    name="igic",
                    unit="percent",
                    rate=Decimal(rate),
                    basis="tariff_plus_excise",
                    valid_from=start,
                    valid_until=end,
                    sources=sources,
                ),
            )
        )
    return tuple(rules)


FiscalCatalog = tuple[FiscalRule, ...]
FISCAL_CATALOG_V1 = catalog_v1()
HISTORICAL_FISCAL_CATALOG = historical_catalog()
FISCAL_CATALOG = (*HISTORICAL_FISCAL_CATALOG, *FISCAL_CATALOG_V1)


def regime_for(territory: Territory) -> Literal["state", "canary"] | None:
    match territory:
        case Territory.MAINLAND | Territory.BALEARIC_ISLANDS:
            return "state"
        case Territory.CANARY_ISLANDS:
            return "canary"
        case _:
            return None


def dates_for(profile: TaxProfile, catalog: FiscalCatalog = FISCAL_CATALOG_V1) -> set[date]:
    regime = regime_for(profile.territory)
    return {
        day
        for rule in catalog
        if rule.regime == regime
        for day in (rule.tax.valid_from, rule.tax.valid_until)
        if day != date.max
    }


def resolve(
    day: date, profile: TaxProfile, catalog: FiscalCatalog = FISCAL_CATALOG_V1
) -> tuple[GrossStatus, list[TaxRate]]:
    regime = regime_for(profile.territory)
    applicable = [
        rule
        for rule in catalog
        if rule.regime == regime and rule.tax.valid_from <= day < rule.tax.valid_until
    ]
    common = [rule.tax for rule in applicable if rule.tax_use is None]
    if not common:
        return GrossStatus.RULES_UNVERIFIED, []
    excise = {rule.tax_use: rule.tax for rule in applicable if rule.tax_use is not None}
    if regime == "canary":
        return GrossStatus.AVAILABLE, common
    if profile.tax_use == TaxUse.MIXED:
        percent = profile.professional_use_percent
        if percent is None:
            return GrossStatus.PERCENTAGE_REQUIRED, common
        percentages = [(TaxUse.PROFESSIONAL, percent), (TaxUse.NON_FUEL, 100 - percent)]
    else:
        percentages = [(profile.tax_use, Decimal(100))]
    taxes = common.copy()
    for use, percentage in percentages:
        if percentage:
            if use not in excise:
                return GrossStatus.RULES_UNVERIFIED, []
            taxes.append(excise[use].model_copy(update={"usage_percent": percentage}))
    return GrossStatus.AVAILABLE, taxes


def gross_amounts(
    fixed: Decimal, variable: Decimal, rates: list[TaxRate]
) -> tuple[Decimal, Decimal]:
    rate = sum((item.rate for item in rates if item.unit == "percent"), Decimal(0))
    excise = sum(
        (
            item.rate * GJ_PER_KWH * item.usage_percent / 100
            for item in rates
            if item.unit == "EUR/GJ" and item.usage_percent is not None
        ),
        Decimal(0),
    )
    factor = 1 + rate / 100
    return fixed * factor, (variable + excise) * factor

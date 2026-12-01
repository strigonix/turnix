import re
from collections.abc import Iterator
from datetime import date

from turnix.models import (
    GrossStatus,
    PriceTerm,
    Publication,
    TariffAmount,
    TariffId,
    TariffPrice,
    TaxProfile,
    Territory,
)
from turnix.taxes import FISCAL_CATALOG_V1, FiscalCatalog, dates_for, gross_amounts, resolve


def intervals(
    publications: list[Publication],
    profile: TaxProfile,
    fiscal: FiscalCatalog = FISCAL_CATALOG_V1,
) -> Iterator[tuple[Publication, date, date | None]]:
    superseded = {item.corrects for item in publications if item.corrects}
    active = sorted(
        (item for item in publications if item.source.boe_id not in superseded),
        key=lambda item: item.effective_from,
    )
    boundaries = dates_for(profile, fiscal)
    regional: list[tuple[Publication, date | None, dict[TariffId, TariffAmount]]] = []
    if profile.territory == Territory.CANARY_ISLANDS:
        for item in active:
            rates = [
                rate
                for rate in item.island_tariffs or []
                if rate.product == "natural_gas" and rate.geography == "canary_islands"
            ]
            if not rates:
                continue
            mapped = {}
            identifiers: dict[str, TariffId] = {
                amount.tariff: amount.tariff for amount in item.tariffs
            }
            for rate in rates:
                match = re.fullmatch(r"T(?:UR)?\.\s*([123])", rate.label)
                if match is None:
                    continue
                equivalent = identifiers.get(f"TUR.{match[1]}")
                if equivalent is not None:
                    mapped[equivalent] = TariffAmount(
                        tariff=equivalent,
                        fixed=rate.fixed,
                        variable_cents=rate.variable_cents,
                        consumption_band=rate.consumption_band,
                    )
            end = rates[0].valid_until
            regional.append((item, end, mapped))
            boundaries.add(item.effective_from)
            if end is not None:
                boundaries.add(end)

    national = [item for item in active if item.tariffs]
    for index, item in enumerate(national):
        start = item.effective_from
        end = item.effective_until
        if index + 1 < len(national):
            next_start = national[index + 1].effective_from
            end = min(end, next_start) if end is not None else next_start
        internal = sorted(day for day in boundaries if start < day and (end is None or day < end))
        starts = [start, *internal]
        for left, right in zip(starts, [*internal, end], strict=True):
            selected = item
            for regional_pub, regional_end, regional_amounts in reversed(regional):
                if regional_pub.effective_from <= left and (
                    regional_end is None or left < regional_end
                ):
                    codes = [amount.tariff for amount in item.tariffs]
                    if all(code in regional_amounts for code in codes):
                        selected = regional_pub.model_copy(
                            update={"tariffs": [regional_amounts[code] for code in codes]}
                        )
                    break
            yield selected, left, right


def quote(
    publication: Publication,
    start: date,
    end: date | None,
    profile: TaxProfile,
    tariff: TariffId | None = None,
    *,
    fiscal: FiscalCatalog = FISCAL_CATALOG_V1,
) -> list[TariffPrice]:
    status, rates = resolve(start, profile, fiscal)
    prices = []
    for amount in publication.tariffs:
        if tariff is not None and amount.tariff != tariff:
            continue
        fixed, variable = amount.fixed, amount.variable
        fixed_gross, variable_gross = (None, None)
        if status == GrossStatus.AVAILABLE:
            fixed_gross, variable_gross = gross_amounts(fixed, variable, rates)
        prices.append(
            TariffPrice(
                tariff=amount.tariff,
                valid_from=start,
                valid_until=end,
                source=publication.source,
                taxes=rates,
                gross_status=status,
                supersedes_boe_id=publication.corrects,
                fixed=PriceTerm(unit="customer/month", net=fixed, gross=fixed_gross),
                variable=PriceTerm(unit="kWh", net=variable, gross=variable_gross),
                published_variable_cents_per_kwh=amount.variable_cents,
            )
        )
    return prices

from datetime import date
from decimal import Decimal

import pytest

from turnix.database import Evidence
from turnix.models import GrossStatus, IslandTariffAmount, TaxProfile, TaxUse, Territory
from turnix.prices import intervals, quote
from turnix.taxes import dates_for, gross_amounts, resolve, territory_for


def profile(
    code: str,
    use: TaxUse = TaxUse.NON_FUEL,
    percent: Decimal | None = None,
) -> TaxProfile:
    return TaxProfile(
        province_code=code,
        tax_use=use,
        territory=territory_for(code),
        professional_use_percent=percent,
    )


@pytest.mark.parametrize(
    ("date_string", "vat", "excise"),
    [
        ("2026-03-21", "21", "0.65"),
        ("2026-03-22", "10", "0.30"),
        ("2026-06-30", "10", "0.30"),
        ("2026-07-01", "21", "0.39"),
        ("2026-08-01", "21", "0.48"),
        ("2026-09-01", "21", "0.56"),
        ("2026-10-01", "21", "0.65"),
        ("2026-11-01", "21", "0.65"),
        ("2026-12-01", "21", "0.65"),
    ],
)
def test_vat_and_non_fuel_excise_windows(date_string: str, vat: str, excise: str) -> None:
    status, taxes = resolve(date.fromisoformat(date_string), profile("47"))
    assert status == GrossStatus.AVAILABLE
    assert [(item.name, item.rate) for item in taxes] == [
        ("vat", Decimal(vat)),
        ("hydrocarbon_excise", Decimal(excise)),
    ]


def test_mixed_use_fixed_and_variable_bases() -> None:
    day = date(2026, 10, 1)
    assert resolve(day, profile("07", TaxUse.MIXED))[0] == GrossStatus.PERCENTAGE_REQUIRED
    status, taxes = resolve(day, profile("07", TaxUse.MIXED, Decimal("25")))
    assert status == GrossStatus.AVAILABLE
    assert [(tax.reference, tax.usage_percent) for tax in taxes[1:]] == [
        ("1.10.2", Decimal(25)),
        ("1.10.1", Decimal(75)),
    ]
    assert gross_amounts(Decimal("3.83"), Decimal("0.05252590"), taxes) == (
        Decimal("4.6343"),
        Decimal("0.065843239"),
    )


def test_territories_and_unverified_rules() -> None:
    day = date(2026, 11, 26)
    assert territory_for("07") == Territory.BALEARIC_ISLANDS
    for code in ("35", "38"):
        status, taxes = resolve(day, profile(code))
        assert status == GrossStatus.AVAILABLE
        assert [(item.name, item.rate) for item in taxes] == [("igic", Decimal(0))]
    for code in ("51", "52"):
        assert resolve(day, profile(code)) == (GrossStatus.RULES_UNVERIFIED, [])
    assert resolve(date(2027, 1, 1), profile("28"))[0] == GrossStatus.RULES_UNVERIFIED
    assert not dates_for(profile("51"))


def test_price_history_includes_fiscal_boundaries(evidence_2026: list[Evidence]) -> None:
    publications = [entry.publication for entry in evidence_2026]
    tax_profile = profile("47")
    results = list(intervals(publications, tax_profile))
    assert [entry[1] for entry in results][:4] == [
        date(2026, 1, 1),
        date(2026, 3, 22),
        date(2026, 4, 1),
        date(2026, 7, 1),
    ]
    assert results[0][2] == date(2026, 3, 22)
    assert results[2][0].source.boe_id == "BOE-A-2026-7193"
    last = quote(*results[-1], tax_profile, tariff="TUR.1")
    assert last[0].variable.gross is None
    assert last[0].variable.net == Decimal("0.05252590")


@pytest.mark.parametrize("code", ["35", "38", "47"])
def test_regional_rates_apply_only_in_canarias_and_within_their_published_dates(
    evidence_2026: list[Evidence], code: str
) -> None:
    start = date(2026, 10, 10)
    end = date(2026, 10, 24)
    source = evidence_2026[-1].publication
    original = source.model_copy(update={"effective_from": date(2026, 10, 1)})
    publication = source.model_copy(
        update={
            "effective_from": start,
            "effective_until": date(2026, 11, 1),
            "source": source.source.model_copy(update={"boe_id": "BOE-REGIONAL"}),
            "island_tariffs": [
                IslandTariffAmount(
                    label=f"T. {tariff.tariff[-1]}",
                    product="natural_gas",
                    geography="canary_islands",
                    fixed=Decimal("3.00"),
                    variable_cents=Decimal("5.21"),
                    valid_until=end,
                )
                for tariff in source.tariffs
            ],
        }
    )
    tax_profile = profile(code)
    windows = list(intervals([publication, original], tax_profile))
    dates = [(left, right) for _, left, right in windows]
    assert dates[0] == (date(2026, 10, 1), start)
    if code == "47":
        assert dates[1:] == [(start, date(2026, 11, 1))]
        assert windows[1][0].tariffs == source.tariffs
        return

    assert dates[1:] == [(start, end), (end, date(2026, 11, 1))]
    [price] = quote(*windows[1], tax_profile, tariff="TUR.1")
    assert price.fixed.net == Decimal("3.00")
    assert price.variable.net == Decimal("0.0521")
    assert price.source.boe_id == "BOE-REGIONAL"
    assert windows[2][0].tariffs == source.tariffs


def test_replacement_boe_supersedes_original_regardless_of_input_order(
    evidence_2026: list[Evidence],
) -> None:
    original = evidence_2026[-1].publication
    correction = original.model_copy(
        update={
            "corrects": original.source.boe_id,
            "source": original.source.model_copy(update={"boe_id": "BOE-CORRECTION"}),
        }
    )
    tax_profile = profile("47")
    windows = list(intervals([correction, original], tax_profile))
    assert windows
    assert all(item.source.boe_id == "BOE-CORRECTION" for item, _, _ in windows)
    [price] = quote(*windows[0], tax_profile, tariff="TUR.1")
    assert price.supersedes_boe_id == original.source.boe_id

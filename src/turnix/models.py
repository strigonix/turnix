from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

TariffId = Literal["TUR.1", "TUR.2", "TUR.3"]
TariffProduct = Literal["natural_gas", "manufactured_gas_or_propanated_air"]
InsularGeography = Literal["canary_islands", "insular_transition"]


class TaxUse(StrEnum):
    GENERAL = "general"
    NON_FUEL = "non_fuel_or_stationary_engine"
    PROFESSIONAL = "professional_industrial"
    MIXED = "mixed_professional_other"


class Territory(StrEnum):
    MAINLAND = "mainland"
    BALEARIC_ISLANDS = "balearic_islands"
    CANARY_ISLANDS = "canary_islands"
    CEUTA = "ceuta"
    MELILLA = "melilla"


class GrossStatus(StrEnum):
    AVAILABLE = "available"
    PERCENTAGE_REQUIRED = "professional_use_percent_required"
    RULES_UNVERIFIED = "tax_rules_unverified"


class Source(BaseModel):
    boe_id: str
    title: str
    published_on: date
    resolution_date: date
    html_url: str
    xml_url: str


class TariffAmount(BaseModel):
    tariff: TariffId
    fixed: Decimal
    variable_cents: Decimal

    consumption_band: str | None = None

    @property
    def variable(self) -> Decimal:
        return self.variable_cents / 100


class PublishedTariffAmount(BaseModel):
    label: str
    fixed: Decimal
    variable_cents: Decimal
    consumption_band: str | None = Field(default=None, exclude_if=lambda value: value is None)


class IslandTariffAmount(PublishedTariffAmount):
    product: TariffProduct
    geography: InsularGeography
    valid_until: date | None = Field(default=None, exclude=True)


class Publication(BaseModel):
    source: Source
    effective_from: date
    tariffs: list[TariffAmount]
    corrects: str | None = None
    insular_rate_source: str | None = None
    continues_boe_id: str | None = None
    additional_tariffs: list[PublishedTariffAmount] = Field(default_factory=list)
    effective_until: date | None = None
    island_tariffs: list[IslandTariffAmount] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class TaxProfile(BaseModel):
    province_code: str
    territory: Territory
    tax_use: TaxUse
    professional_use_percent: Decimal | None = None


class TaxRate(BaseModel):
    name: Literal["vat", "igic", "ipsi", "hydrocarbon_excise"]
    unit: Literal["percent", "EUR/GJ"]
    rate: Decimal
    basis: Literal["tariff_plus_excise", "energy"]
    valid_from: date
    valid_until: date
    sources: list[str]
    reference: str | None = None
    usage_percent: Decimal | None = None


class PriceTerm(BaseModel):
    currency: Literal["EUR"] = "EUR"
    unit: Literal["customer/month", "kWh"]
    net: Decimal
    gross: Decimal | None


class TariffPrice(BaseModel):
    tariff: TariffId
    valid_from: date
    valid_until: date | None
    source: Source
    taxes: list[TaxRate]
    gross_status: GrossStatus
    fixed: PriceTerm
    variable: PriceTerm
    published_variable_cents_per_kwh: Decimal
    supersedes_boe_id: str | None


class CurrentPrices(BaseModel):
    as_of: date
    tax_profile: TaxProfile
    validity_status: Literal["within_validity", "open_ended", "expired"]
    prices: list[TariffPrice]


class HistoricalPrices(BaseModel):
    from_date: date
    to_date: date
    tax_profile: TaxProfile
    page: int
    page_size: int
    next_page: int | None
    prices: list[TariffPrice]


class ErrorDetail(BaseModel):
    code: str
    message: str
    fields: list[str] | None = None


class ErrorResponse(BaseModel):
    detail: ErrorDetail


class Health(BaseModel):
    status: Literal["ok", "unavailable"]

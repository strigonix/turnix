from datetime import date
from decimal import Decimal
from typing import Any

import httpx
from pydantic import BaseModel

INE_SERIES = "https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/"
INE_GAS = INE_SERIES + "IPC291842"
INE_CANARY_FUELS = INE_SERIES + "IPC303655"


class FiscalIndexPending(ValueError):
    pass


class IndexObservation(BaseModel):
    month: date
    variation: Decimal
    source: str = INE_GAS


class AnnualIndex:
    def __init__(self, client: httpx.Client, source: str, name: str) -> None:
        self.client = client
        self.source = source
        self.name = name
        self.years: dict[int, dict[int, Decimal]] = {}

    def rate(self, month: date) -> Decimal:
        if month.year not in self.years:
            self.years[month.year] = self._read_year(month.year)
        value = self.years[month.year].get(month.month)
        if value is None:
            raise FiscalIndexPending(f"The official CPI for {month:%Y-%m} is not available.")
        return value

    def _read_year(self, year: int) -> dict[int, Decimal]:
        try:
            response = self.client.get(
                self.source,
                params={"date": f"{year}0101:{year}1231"},
                headers={"Accept": "application/json"},
            )
            response.raise_for_status()
            data: dict[str, Any] = response.json(parse_float=Decimal)
            if data["COD"] != self.source.rsplit("/", 1)[-1] or data["Nombre"].strip() != self.name:
                raise ValueError("Unexpected CPI series.")
            values: dict[int, Decimal] = {}
            for row in data["Data"]:
                if (
                    row["Anyo"] == year
                    and not row["Secreto"]
                    and row["Valor"] is not None
                    and row["FK_TipoDato"] == 1
                    and 1 <= row["FK_Periodo"] <= 12
                ):
                    values[row["FK_Periodo"]] = Decimal(row["Valor"])
            return values
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise FiscalIndexPending("The official CPI could not be read.") from error


class GasIndex(AnnualIndex):
    def __init__(self, client: httpx.Client) -> None:
        super().__init__(client, INE_GAS, "Nacional. Gas natural. Variación anual.")


class CanaryFuelIndex(AnnualIndex):
    def __init__(self, client: httpx.Client) -> None:
        super().__init__(
            client, INE_CANARY_FUELS, "Canarias. Carburantes y combustibles. Variación anual."
        )

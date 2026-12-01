from collections import defaultdict
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from turnix.config import HISTORY_START
from turnix.fiscal_indices import IndexObservation
from turnix.models import TaxUse
from turnix.taxes import FiscalCatalog, FiscalRule


class FiscalMeasure(BaseModel):
    rule: FiscalRule
    temporary: bool = False
    verified: bool = True


class FiscalPublication(BaseModel):
    boe_id: str
    title: str
    published_on: date
    html_url: str
    xml_url: str | None
    corrects: str | None = None
    measures: list[FiscalMeasure]
    indices: list[IndexObservation] = Field(default_factory=list)


type RuleKey = tuple[str, str, TaxUse | None]


def rule_key(rule: FiscalRule) -> RuleKey:
    return rule.regime, rule.tax.name, rule.tax_use


def effective_catalog(
    baseline: FiscalCatalog, publications: list[FiscalPublication]
) -> FiscalCatalog:
    seed: dict[RuleKey, list[FiscalRule]] = defaultdict(list)
    official: dict[RuleKey, list[tuple[FiscalMeasure, date, str]]] = defaultdict(list)
    for rule in baseline:
        seed[rule_key(rule)].append(rule)
    by_id = {publication.boe_id: publication for publication in publications}
    for publication in publications:
        original = by_id.get(publication.corrects or "")
        for measure in publication.measures:
            if original is not None or (measure.temporary and publication.indices):
                tax = measure.rule.tax
                sources = list(
                    dict.fromkeys(
                        [
                            *tax.sources,
                            *([original.html_url] if original else []),
                            *(item.source for item in publication.indices if measure.temporary),
                        ]
                    )
                )
                rule = measure.rule.model_copy(
                    update={"tax": tax.model_copy(update={"sources": sources})}
                )
                measure = measure.model_copy(update={"rule": rule})
            official[rule_key(measure.rule)].append(
                (measure, publication.published_on, publication.boe_id)
            )

    regional_authority = any(
        measure.rule.regime == "canary"
        and not measure.temporary
        and measure.rule.tax.reference == "33 bis"
        for publication in publications
        for measure in publication.measures
    )
    result: list[FiscalRule] = []
    for key in dict.fromkeys([*seed, *official]):
        defaults = [] if key[0] == "canary" and regional_authority else seed[key]
        evidence = official[key]
        rules = [*defaults, *(item.rule for item, _, _ in evidence)]
        bounds = sorted({day for r in rules for day in (r.tax.valid_from, r.tax.valid_until)})
        last_seeded_day = max((rule.tax.valid_until for rule in defaults), default=date.min)
        for start, end in zip(bounds, bounds[1:], strict=False):
            fallback = next((r for r in defaults if covers(r, start)), None)
            matches = [entry for entry in evidence if covers(entry[0].rule, start)]
            has_replayed_window = fallback is not None and any(
                entry[0].temporary and covers(fallback, entry[0].rule.tax.valid_from)
                for entry in evidence
            )
            selected = select_rule(matches, fallback, has_replayed_window)
            if (
                selected is not None
                and key[0] == "canary"
                and last_seeded_day != date.min
                and start >= last_seeded_day
                and selected.tax.valid_from < last_seeded_day
                and not any(entry[0].rule.tax.valid_from >= last_seeded_day for entry in matches)
            ):
                # The archived historical law cannot establish the rate after a newer regional law.
                selected = None
            if selected is not None:
                result.append(
                    selected.model_copy(
                        update={
                            "tax": selected.tax.model_copy(
                                update={"valid_from": start, "valid_until": end}
                            )
                        }
                    )
                )
    return tuple(result)


def covers(rule: FiscalRule, day: date) -> bool:
    return rule.tax.valid_from <= day < rule.tax.valid_until


def select_rule(
    matches: list[tuple[FiscalMeasure, date, str]],
    fallback: FiscalRule | None,
    has_replayed_window: bool,
) -> FiscalRule | None:
    if not matches:
        return fallback
    measure, _, _ = max(
        matches,
        key=lambda entry: (entry[0].temporary, entry[0].rule.tax.valid_from, entry[1], entry[2]),
    )
    if not measure.verified:
        return None
    # Keep the bounded emergency measures from the seed until their sources are replayed.
    if (
        fallback is not None
        and not measure.temporary
        and not has_replayed_window
        and (
            fallback.tax.valid_from >= date(2026, 1, 1)
            and fallback.tax.valid_from > measure.rule.tax.valid_from
            and fallback.tax.rate != measure.rule.tax.rate
        )
    ):
        return fallback
    return measure.rule


def catalog_differences(
    baseline: FiscalCatalog, publications: list[FiscalPublication]
) -> list[dict[str, str | None]]:
    verified = effective_catalog((), publications)
    checks: list[dict[str, str | None]] = []
    for key in sorted({rule_key(rule) for rule in (*baseline, *verified)}, key=str):
        before = [rule for rule in baseline if rule_key(rule) == key]
        after = [rule for rule in verified if rule_key(rule) == key]
        bounds = sorted(
            {
                HISTORY_START,
                *(
                    day
                    for rule in (*before, *after)
                    for day in (rule.tax.valid_from, rule.tax.valid_until)
                    if day > HISTORY_START
                ),
            }
        )
        for start, end in zip(bounds, bounds[1:], strict=False):
            old = next((item.tax for item in before if covers(item, start)), None)
            new = next((item.tax for item in after if covers(item, start)), None)
            if old is None and new is None:
                continue
            value = old or new
            assert value is not None
            status: Literal["matches", "differs", "missing", "additional"]
            if old is None:
                status = "additional"
            elif new is None:
                status = "missing"
            else:
                status = (
                    "matches"
                    if (old.rate, old.unit, old.basis) == (new.rate, new.unit, new.basis)
                    else "differs"
                )
            checks.append(
                {
                    "regime": key[0],
                    "tax": key[1],
                    "use": key[2],
                    "from": start.isoformat(),
                    "until": None if end == date.max else end.isoformat(),
                    "unit": value.unit,
                    "basis": value.basis,
                    "stored_rate": None if old is None else str(old.rate),
                    "xml_rate": None if new is None else str(new.rate),
                    "xml_sources": None if new is None else " ".join(new.sources),
                    "status": status,
                }
            )
    return checks

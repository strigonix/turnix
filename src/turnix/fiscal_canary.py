import re
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from turnix.boe import MONTHS, BoeError, fiscal_date, plain
from turnix.fiscal_boe import DAY, END, PERCENT, START, make_measure
from turnix.fiscal_indices import INE_CANARY_FUELS, FiscalIndexPending, IndexObservation
from turnix.fiscal_rules import FiscalMeasure

IGIC = "impuesto general indirecto canario"
HEAD = re.compile(rf"(?m)^[ \t«“]*articulo (\d+)[.-]+ tipo impositivo en el {IGIC}.*")
NEXT = re.compile(r"(?m)^[ \t]*articulo \d+\.[- ]|^[ \t]*disposicion final ")
TEMP = re.compile(r"sera aplicable el tipo (cero|\d+(?:[,.]\d+)? por ciento)")
SUPPLY = re.compile(r"(?:entrega|importacion|entregas|importaciones) ")
GAS = re.compile(r"\b(?:y el gas|(?:el )?gas natural|(?:el )?gas(?=,))\b")
CPI = re.compile(
    rf"en el mes de ([a-z]+) la variacion en canarias del ipc de las gasolinas y "
    rf"gasoleos no supera en mas de un {PERCENT} .*? "
    r"dejara de aplicarse en el mes de ([a-z]+)\b"
)
EFFECTIVE = re.compile(rf"entrara en vigor el dia {DAY}")
BASE_34 = re.compile(
    rf"(?ms)^articulo 34\.[- ]+tipo de gravamen superreducido\.\s*"
    rf"uno\. el tipo de gravamen superreducido del {PERCENT} .*?\s+"
    r"energia electrica, .*?\s+texto refundido, gas y vapor\."
)
STANDARD = re.compile(rf"el tipo especifico del {PERCENT} sera aplicable a las entregas")
CORRECTION = re.compile(
    r"en el primer parrafo del articulo (\d+): donde dice:.*?"
    r"(?P<old>excepcionalmente .*?) debe decir:.*?(?P<new>excepcionalmente .*)"
)
DECREE = re.compile(r"decreto\s*-?\s*ley (\d+/\d{4})\b")


def pdf_text(document: bytes, identifier: str) -> str:
    try:
        pdf = PdfReader(BytesIO(document))
        lines = "\n".join(page.extract_text() for page in pdf.pages).splitlines()
    except (PdfReadError, ValueError) as error:
        raise BoeError("The BOC PDF text could not be extracted.") from error
    if not any(plain(line) == identifier.lower() for line in lines):
        raise BoeError("The official BOC PDF does not contain the expected identifier.")
    return "\n".join(
        plain(line)
        for line in lines
        if not plain(line).startswith(("http", "boc-a-", "boletin oficial de canarias num."))
    )


def operative_text(text: str) -> str:
    if not re.search(r"(?m)^dispongo:", text):
        raise BoeError("The BOC decree has no recognizable operative section.")
    return re.split(r"(?m)^dispongo:", text, maxsplit=1)[1]


def primary_article(text: str) -> tuple[int, str] | None:
    body = operative_text(text)
    heading = HEAD.search(body)
    if heading is None:
        return None
    tail = body[heading.end() :]
    next_heading = NEXT.search(tail)
    article = plain(tail[: next_heading.start()] if next_heading else tail)
    start = re.search(r"(?:uno\. )?excepcionalmente ", article)
    return int(heading[1]), article[start.start() :] if start else article


def effective_day(text: str, publication: date) -> date | None:
    final = re.search(r"(?ms)^disposicion final [^\n]*entrada en vigor\.(.*?)(?:^dado en|\Z)", text)
    if final is None:
        return None
    body = plain(final[1])
    if re.search(r"entrara en vigor el dia siguiente (?:a|al de) su publicacion", body):
        return publication + timedelta(days=1)
    if explicit := EFFECTIVE.search(body):
        return fiscal_date(explicit)
    return None


def base_measure(text: str, publication: date, source: str) -> FiscalMeasure | None:
    match = BASE_34.search(text)
    if match is None:
        return None
    start = effective_day(text, publication)
    if start is None:
        raise BoeError("The revised Canary IGIC base rate has no verifiable effective date.")
    return make_measure("igic", match[1], start, date.max, source, reference="34")


def corrected_article(original: tuple[int, str], correction: str) -> tuple[int, str]:
    match = CORRECTION.search(plain(correction))
    if (
        match is None
        or int(match[1]) != original[0]
        or not original[1].startswith(match["old"].strip(" .«»“”") + ".")
    ):
        raise BoeError("The BOC correction does not match the original IGIC paragraph.")
    old = match["old"].strip(" .«»“”")
    return original[0], match["new"].strip(" .«»“”") + original[1][len(old) :]


def canary_measures(
    article: str, start_hint: date | None, source: str, observe: Callable[[date], Decimal]
) -> tuple[list[FiscalMeasure], list[IndexObservation]]:
    first_clause = re.split(
        r" (?:(?:no obstante, |igualmente, )?si en el mes|dos\. con efectos)", article
    )[0]
    amount = TEMP.search(first_clause)
    if amount is None or not SUPPLY.search(first_clause) or not GAS.search(first_clause):
        return [], []
    explicit = START.search(first_clause)
    start = fiscal_date(explicit) if explicit else start_hint
    until = END.search(first_clause)
    if (
        start is None
        or until is None
        or (explicit is None and "desde la entrada en vigor" not in first_clause)
    ):
        raise BoeError("The Canary IGIC measure has unsupported dates.")
    end = fiscal_date(until) + timedelta(days=1)
    conditions = {}
    for check in CPI.finditer(article):
        observation = date(start.year, MONTHS.index(check[1]) + 1, 1)
        applies = date(start.year, MONTHS.index(check[3]) + 1, 1)
        if applies < start:
            applies = applies.replace(year=start.year + 1)
        if observation >= applies:
            observation = observation.replace(year=applies.year - 1)
        if not start <= applies < end or applies in conditions:
            raise BoeError("The Canary IGIC measure has ambiguous CPI months.")
        conditions[applies] = (observation, Decimal(check[2].replace(",", ".")))
    if len(conditions) != article.count("dejara de aplicarse en el mes"):
        raise BoeError("The Canary IGIC measure has unsupported CPI conditions.")

    rate = "0" if amount[1] == "cero" else amount[1].split()[0]
    measures = []
    observations = []
    boundary = start
    for month, (observation, threshold) in sorted(conditions.items()):
        if boundary < month:
            measures.append(make_measure("igic", rate, boundary, month, source, temporary=True))
        boundary = min(end, (month.replace(day=28) + timedelta(days=4)).replace(day=1))
        try:
            variation = observe(observation)
        except FiscalIndexPending:
            measure = make_measure("igic", rate, month, boundary, source, temporary=True)
            measures.append(measure.model_copy(update={"verified": False}))
            continue
        observations.append(
            IndexObservation(month=observation, variation=variation, source=INE_CANARY_FUELS)
        )
        if variation > threshold:
            measures.append(make_measure("igic", rate, month, boundary, source, temporary=True))
    if boundary < end:
        measures.append(make_measure("igic", rate, boundary, end, source, temporary=True))
    if (
        (standard := STANDARD.search(article))
        and "articulo 33 bis" in article
        and GAS.search(article[standard.start() :])
        and (effective := START.search(article, article.find("dos. con efectos")))
    ):
        measures.append(
            make_measure(
                "igic", standard[1], fiscal_date(effective), date.max, source, reference="33 bis"
            )
        )
    return measures, observations

import re
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser
from threading import Event
from urllib.parse import urlsplit

import httpx
from sqlalchemy.exc import SQLAlchemyError

from turnix.boe import BoeError, plain
from turnix.database import Database
from turnix.fiscal_canary import (
    DECREE,
    base_measure,
    canary_measures,
    corrected_article,
    effective_day,
    pdf_text,
    primary_article,
)
from turnix.fiscal_indices import CanaryFuelIndex
from turnix.fiscal_rules import FiscalPublication
from turnix.fiscal_storage import FiscalEvidence, FiscalReview
from turnix.migrations import MigrationError

BOC = "https://www.gobiernodecanarias.org"
SEDE = "https://sede.gobiernodecanarias.org"
START_YEAR = 2026
ISSUE = re.compile(r"/boc/(\d{4})/(\d{3})/index\.html")
ISSUE_DATE = re.compile(r"\((\d{4}-\d{2}-\d{2})\)$")
PDF = re.compile(r"/boc/(boc-a-(\d{4}-\d{3})-\d+)\.pdf")
RELEVANT = re.compile(
    r"igic|impuesto general indirecto canario|tributari|medidas fiscales|"
    r"crisis en oriente medio|productos energeticos|presupuestos"
)


class Links(HTMLParser):
    def __init__(self, data: bytes) -> None:
        super().__init__()
        self.links: list[tuple[str, str, str]] = []
        self.current: tuple[str, str] | None = None
        self.label: list[str] = []
        self.feed(data.decode("utf-8"))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            fields = dict(attrs)
            self.current = (fields.get("href") or "", fields.get("title") or "")
            self.label = []

    def handle_data(self, data: str) -> None:
        if self.current:
            self.label.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self.current:
            self.links.append((*self.current, " ".join("".join(self.label).split())))
            self.current = None


@dataclass(frozen=True)
class Issue:
    key: str
    day: date
    url: str


@dataclass(frozen=True)
class Document:
    identifier: str
    day: date
    url: str
    title: str


def issue_list(data: bytes, year: int) -> list[Issue]:
    found: dict[str, Issue] = {}
    for link, title, _ in Links(data).links:
        match, day = ISSUE.fullmatch(link), ISSUE_DATE.search(title)
        if match and day and int(match[1]) == year:
            published = date.fromisoformat(day[1])
            if published.year == year:
                key = f"{year}-{match[2]}"
                found[key] = Issue(key, published, BOC + link)
    if not found:
        raise BoeError("The BOC archive did not contain recognized issue links.")
    return sorted(found.values(), key=lambda item: (item.day, item.key))


def fiscal_documents(data: bytes, issue: Issue) -> list[Document]:
    found: dict[str, Document] = {}
    has_document = False
    for link, _, title in Links(data).links:
        url = urlsplit(link)
        match = PDF.fullmatch(url.path)
        if not match or f"{url.scheme}://{url.netloc}" != SEDE or match[2] != issue.key:
            continue
        has_document = True
        normalized = plain(title)
        if not (
            DECREE.match(normalized)
            or normalized.startswith(("decreto legislativo ", "ley ", "orden "))
            or (normalized.startswith("correccion de errores") and DECREE.search(normalized))
        ):
            continue
        if RELEVANT.search(normalized):
            key = match[1].upper()
            found[key] = Document(key, issue.day, SEDE + url.path, title)
    if not has_document:
        raise BoeError("The BOC summary did not contain documents for the expected issue.")
    return list(found.values())


def fetch(client: httpx.Client, url: str, accept: str) -> bytes:
    try:
        with client.stream("GET", url, headers={"Accept": accept}) as response:
            response.raise_for_status()
            content = bytearray()
            for chunk in response.iter_bytes():
                content.extend(chunk)
                if len(content) > 12 * 1024 * 1024:
                    raise BoeError("The BOC response exceeded the allowed size.")
            return bytes(content)
    except httpx.HTTPError as error:
        raise BoeError("The official BOC source could not be fetched.") from error


def original_for(doc: Document, publications: list[FiscalPublication]) -> FiscalPublication:
    decree = DECREE.search(plain(doc.title))
    if decree is None:
        raise BoeError("The BOC correction does not identify its original decree.")
    expected = decree[1]
    originals = [
        item
        for item in publications
        if item.boe_id.startswith("BOC-A-")
        and item.published_on <= doc.day
        and (match := DECREE.match(plain(item.title))) is not None
        and match[1] == expected
    ]
    if len(originals) != 1:
        raise BoeError("The original BOC decree could not be identified uniquely.")
    return originals[0]


def read_document(
    doc: Document,
    raw: bytes,
    database: Database,
    known: list[FiscalPublication],
    cpi: CanaryFuelIndex,
) -> FiscalEvidence | None:
    body = pdf_text(raw, doc.identifier)
    normalized_title = plain(doc.title)
    if normalized_title.startswith("decreto legislativo"):
        base = base_measure(body, doc.day, doc.url)
        if base is not None:
            return FiscalEvidence(
                FiscalPublication(
                    boe_id=doc.identifier,
                    title=doc.title,
                    published_on=doc.day,
                    html_url=doc.url,
                    xml_url=None,
                    measures=[base],
                ),
                raw,
            )
    if not (
        DECREE.match(normalized_title) or normalized_title.startswith("correccion")
    ) and "tipo impositivo en el impuesto general indirecto canario aplicable" not in plain(body):
        return None
    correction = normalized_title.startswith("correccion")
    corrects = None
    if correction:
        if "primer parrafo del articulo" not in plain(body):
            return None
        original = original_for(doc, known)
        original_raw = database.regional_pdf(original.boe_id)
        if original_raw is None:
            raise BoeError("The original BOC PDF is missing from the archive.")
        source = pdf_text(original_raw, original.boe_id)
        base_article = primary_article(source)
        if base_article is None:
            return None
        article = corrected_article(base_article, body)
        start = effective_day(source, original.published_on)
        corrects = original.boe_id
    else:
        original_article = primary_article(body)
        if original_article is None:
            return None
        article = original_article
        start = effective_day(body, doc.day)
    measures, indices = canary_measures(article[1], start, doc.url, cpi.rate)
    return FiscalEvidence(
        FiscalPublication(
            boe_id=doc.identifier,
            title=doc.title,
            published_on=doc.day,
            html_url=doc.url,
            xml_url=None,
            corrects=corrects,
            measures=measures,
            indices=indices,
        ),
        raw,
    )


def scan_canary(
    database: Database,
    client: httpx.Client,
    last_day: date,
    *,
    stopped: Event | None = None,
    rescan_since: date | None = None,
) -> bool:
    with database.lock("boc-fiscal", 0) as lock:
        if lock is None:
            return False
        try:
            return scan_issues(database, client, last_day, stopped, rescan_since)
        except (BoeError, ValueError, SQLAlchemyError, MigrationError, OSError) as error:
            reason = str(error) if isinstance(error, BoeError) else "The BOC fiscal scan failed."
            database.record_failure(last_day, "boc_fiscal_scan", None, reason)
            return False


def scan_issues(
    database: Database,
    client: httpx.Client,
    last_day: date,
    stopped: Event | None,
    rescan_since: date | None,
) -> bool:
    checked = database.regional_issues()
    known = {item.boe_id: item for item in database.fiscal_publications()}
    cpi = CanaryFuelIndex(client)
    complete = True
    base_issue = Issue("2025-207", date(2025, 10, 20), f"{BOC}/boc/2025/207/index.html")
    if last_day >= date(START_YEAR, 1, 1) and base_issue.key not in checked:
        source = fetch(client, base_issue.url, "text/html")
        rows, reviews, complete = scan_issue(database, client, base_issue, source, known, cpi)
        if not any(m.rule.tax.reference == "34" for row in rows for m in row.publication.measures):
            raise BoeError("The original BOC consolidated IGIC rate could not be verified.")
        database.save_fiscal_scans([], rows, reviews, boc_issues=[base_issue.key])
    for year in range(START_YEAR, last_day.year + 1):
        listing = fetch(client, f"{BOC}/boc/archivo/{year}/", "text/html")
        batch = []
        for issue in issue_list(listing, year):
            if stopped is not None and stopped.is_set():
                return False
            force = rescan_since is not None and issue.day >= rescan_since
            if issue.day > last_day or (issue.key in checked and not force):
                continue
            data = fetch(client, issue.url, "text/html")
            evidence, reviews, resolved = scan_issue(
                database, client, issue, data, known, cpi, force=force
            )
            complete &= resolved
            if resolved:
                batch.append(issue.key)
            if evidence or reviews or len(batch) >= 28:
                database.save_fiscal_scans([], evidence, reviews, boc_issues=batch)
                batch.clear()
                known.update((entry.publication.boe_id, entry.publication) for entry in evidence)
        database.save_fiscal_scans([], [], boc_issues=batch)
    return complete


def scan_issue(
    database: Database,
    client: httpx.Client,
    issue: Issue,
    data: bytes,
    known: dict[str, FiscalPublication],
    cpi: CanaryFuelIndex,
    *,
    force: bool = False,
) -> tuple[list[FiscalEvidence], list[FiscalReview], bool]:
    evidence = []
    reviews = []
    complete = True
    for doc in fiscal_documents(data, issue):
        stored = known.get(doc.identifier)
        if not force and stored is not None and all(item.verified for item in stored.measures):
            continue
        try:
            raw = database.regional_pdf(doc.identifier)
            if raw is None:
                raw = fetch(client, doc.url, "application/pdf")
        except BoeError as error:
            database.record_failure(doc.day, "boc_fiscal_download", doc.identifier, str(error))
            complete = False
            continue
        try:
            item = read_document(doc, raw, database, list(known.values()), cpi)
        except (BoeError, ValueError) as error:
            reviews.append(
                FiscalReview(published_on=doc.day, boe_id=doc.identifier, reason=str(error))
            )
            continue
        if item is not None:
            evidence.append(item)
            complete &= all(measure.verified for measure in item.publication.measures)
    return evidence, reviews, complete

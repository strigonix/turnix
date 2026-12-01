import logging
from datetime import date, timedelta
from threading import Event

from sqlalchemy.exc import SQLAlchemyError

from turnix.boc import scan_canary
from turnix.boe import BACKFILL_BATCH, BOE, BoeClient, BoeError, Candidate
from turnix.config import BOE_START, HISTORY_START
from turnix.database import Database
from turnix.fiscal_boe import is_fiscal_candidate, parse_fiscal_document
from turnix.fiscal_indices import CanaryFuelIndex, FiscalIndexPending, GasIndex
from turnix.fiscal_storage import FiscalEvidence, FiscalEvidenceConflict, FiscalReview
from turnix.migrations import MigrationError

LOG = logging.getLogger(__name__)
# Opening rules in force before the first TUR publication.
CANARY_BOE = ("BOE-A-2026-12302", date(2026, 6, 8))
OPENING_SOURCES = [
    ("BOE-A-1993-13663", date(1993, 5, 27)),
    ("BOE-A-1994-28967", date(1994, 12, 31)),
    ("BOE-A-2005-19003", date(2005, 11, 19)),
]


def scan_fiscal(
    database: Database,
    boe: BoeClient,
    since: date,
    last_day: date,
    *,
    historical: bool = False,
    rescan: bool = False,
    stopped: Event | None = None,
) -> bool:
    if not HISTORY_START <= since <= last_day:
        raise ValueError(f"Choose a date from {HISTORY_START} through {last_day}.")
    with database.lock("boe-fiscal", 0) as lock:
        if lock is None:
            return False
        sources = [*OPENING_SOURCES, CANARY_BOE] if last_day >= CANARY_BOE[1] else OPENING_SOURCES
        anchors_ok = replay_fiscal_documents(database, boe, sources)
        return (
            scan_range(database, boe, since, last_day, historical, rescan, stopped) and anchors_ok
        )


def scan_range(
    database: Database,
    boe: BoeClient,
    since: date,
    last_day: date,
    historical: bool,
    rescan: bool,
    stopped: Event | None,
) -> bool:
    scanned = database.fiscal_scanned(since, last_day)
    known = {
        item.boe_id
        for item in database.fiscal_publications()
        if all(measure.verified for measure in item.measures)
    }
    recent = last_day - timedelta(days=2)
    scans: list[tuple[date, bool]] = []
    evidence: list[FiscalEvidence] = []
    reviews: list[FiscalReview] = []
    completed = True
    cpi = GasIndex(boe.client)
    regional = CanaryFuelIndex(boe.client)
    days = range((last_day - since).days + 1)
    for offset in reversed(days) if historical else days:
        if stopped is not None and stopped.is_set():
            return False
        day = since + timedelta(days=offset)
        if day in scanned and not rescan and (historical or day < recent):
            continue
        try:
            candidates = boe.summary(day, is_fiscal_candidate)
        except BoeError as error:
            database.record_failure(day, "fiscal_summary", None, str(error))
            completed = False
            continue
        changed, issues, successful = collect_fiscal(
            database, boe, candidates or [], known, rescan, cpi, regional
        )
        reviews.extend(issues)
        evidence.extend(changed)
        if successful:
            scans.append((day, candidates is not None))
        else:
            completed = False
        if len(scans) >= BACKFILL_BATCH or evidence:
            if not save_batch(database, day, scans, evidence, reviews):
                return False
            scans.clear()
            evidence.clear()
            reviews.clear()
            if historical and offset % (BACKFILL_BATCH * 4) < BACKFILL_BATCH:
                LOG.info("Fiscal summaries scanned through %s (target %s).", day, since)
    return save_batch(database, since, scans, evidence, reviews) and completed


def replay_fiscal_documents(
    database: Database,
    boe: BoeClient,
    sources: list[tuple[str, date]],
) -> bool:
    known = {
        item.boe_id
        for item in database.fiscal_publications()
        if all(measure.verified for measure in item.measures)
    }
    candidates = [
        Candidate(
            boe_id,
            "",
            day,
            f"{BOE}/diario_boe/txt.php?id={boe_id}",
            f"{BOE}/diario_boe/xml.php?id={boe_id}",
        )
        for boe_id, day in sources
        if boe_id not in known
    ]
    evidence, reviews, complete = collect_fiscal(
        database, boe, candidates, set(), True, GasIndex(boe.client), CanaryFuelIndex(boe.client)
    )
    return not candidates or (
        save_batch(database, candidates[-1].published_on, [], evidence, reviews)
        and complete
        and len(evidence) == len(candidates)
    )


def collect_fiscal(
    database: Database,
    boe: BoeClient,
    candidates: list[Candidate],
    known: set[str],
    rescan: bool,
    cpi: GasIndex,
    regional: CanaryFuelIndex,
) -> tuple[list[FiscalEvidence], list[FiscalReview], bool]:
    evidence: list[FiscalEvidence] = []
    reviews: list[FiscalReview] = []
    complete = True
    for candidate in candidates:
        if candidate.boe_id in known and not rescan:
            continue
        try:
            xml = database.official_xml(candidate.boe_id)
            if xml is None:
                xml = boe.document_xml(candidate)
        except BoeError as error:
            database.record_failure(
                candidate.published_on, "fiscal_download", candidate.boe_id, str(error)
            )
            complete = False
            continue
        try:
            publication = parse_fiscal_document(candidate, xml, cpi.rate, regional.rate)
        except FiscalIndexPending as error:
            database.record_failure(
                candidate.published_on, "fiscal_dependency", candidate.boe_id, str(error)
            )
            complete = False
            continue
        except (BoeError, ValueError) as error:
            reviews.append(
                FiscalReview(
                    published_on=candidate.published_on, boe_id=candidate.boe_id, reason=str(error)
                )
            )
            continue
        if publication is not None:
            evidence.append(FiscalEvidence(publication, xml))
            if all(measure.verified for measure in publication.measures):
                known.add(publication.boe_id)
            else:
                complete = False
    return evidence, reviews, complete


def save_batch(
    database: Database,
    day: date,
    scans: list[tuple[date, bool]],
    evidence: list[FiscalEvidence],
    reviews: list[FiscalReview],
) -> bool:
    if not scans and not evidence and not reviews:
        return True
    try:
        database.save_fiscal_scans(scans, evidence, reviews)
    except FiscalEvidenceConflict as error:
        database.record_failure(day, "fiscal_activation", None, str(error))
        return False
    except SQLAlchemyError, MigrationError, OSError:
        database.record_failure(
            day, "fiscal_activation", None, "The fiscal data migration could not be applied."
        )
        return False
    return True


def ingest_fiscal(
    database: Database, boe: BoeClient, last_day: date, stopped: Event | None = None
) -> bool:
    boe_ok = scan_fiscal(database, boe, BOE_START, last_day, stopped=stopped)
    boc_ok = scan_canary(database, boe.client, last_day, stopped=stopped)
    return boe_ok and boc_ok

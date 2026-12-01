from datetime import date
from decimal import Decimal
from io import BytesIO
from threading import Event
from unittest.mock import MagicMock

import httpx
import pytest
from pypdf import PdfWriter
from pypdf.generic import ContentStream, DecodedStreamObject, DictionaryObject, NameObject

from turnix.boc import BOC, SEDE, scan_canary
from turnix.database import Database
from turnix.fiscal_storage import FiscalEvidence, FiscalReview

DAY = date(2026, 9, 30)
ISSUE = "2026-196"
ORIGINAL = "BOC-A-2026-196-3375"
CORRECTION = "BOC-A-2026-197-3380"
CLAUSE = (
    "excepcionalmente y con efectos desde la entrada en vigor y hasta el dia 31 de "
    "diciembre de 2026, sera aplicable el tipo cero a la entrega de petroleo."
)
REVISED = CLAUSE.replace("petroleo.", "petroleo y el gas.")


def boc_pdf(identifier: str, *lines: str) -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=595, height=842)
    name = NameObject
    page[name("/Resources")] = DictionaryObject(
        {
            name("/Font"): DictionaryObject(
                {
                    name("/F1"): DictionaryObject(
                        {
                            name("/Type"): name("/Font"),
                            name("/Subtype"): name("/Type1"),
                            name("/BaseFont"): name("/Helvetica"),
                        }
                    )
                }
            )
        }
    )
    contents = DecodedStreamObject()
    text = ["BT /F1 8 Tf 20 810 Td"]
    text.extend(f"({line}) Tj 0 -12 Td" for line in (identifier, *lines))
    contents.set_data((" ".join([*text, "ET"])).encode("ascii"))
    page.replace_contents(ContentStream(contents, None))
    with BytesIO() as raw:
        writer.write(raw)
        return raw.getvalue()


def archive(*issues: tuple[str, str]) -> str:
    return " ".join(
        f'<a href="/boc/{number}/index.html" title="BOC ({day})">Issue</a>'
        for number, day in issues
    )


def summary(identifier: str, title: str) -> str:
    return f'<a href="{SEDE}/boc/{identifier.lower()}.pdf">{title}</a>'


def storage() -> MagicMock:
    db = MagicMock(spec=Database)
    db.regional_issues.return_value = {"2025-207"}
    db.fiscal_publications.return_value = []
    db.regional_pdf.return_value = None
    return db


def test_correction_uses_archived_original_and_preserves_its_effective_date() -> None:
    original = boc_pdf(
        ORIGINAL,
        "Dispongo:",
        "Articulo 1.- Tipo impositivo en el Impuesto General Indirecto Canario.",
        CLAUSE,
        "Disposicion final unica. Entrada en vigor.",
        "Entrara en vigor el dia siguiente a su publicacion",
    )
    corrected = boc_pdf(
        CORRECTION,
        f"En el primer parrafo del articulo 1: Donde dice: {CLAUSE} Debe decir: {REVISED}",
    )
    routes: dict[str, str | bytes] = {
        "/boc/archivo/2026/": archive(
            ("2026/196", "2026-09-30"),
            ("2026/197", "2026-10-01"),
            ("2026/198", "2026-10-02"),
        ),
        "/boc/2026/196/index.html": summary(ORIGINAL, "Decreto ley 6/2026 de medidas tributarias"),
        "/boc/2026/197/index.html": summary(
            CORRECTION, "Correccion de errores del Decreto ley 6/2026 de medidas tributarias"
        ),
        f"/boc/{ORIGINAL.lower()}.pdf": original,
        f"/boc/{CORRECTION.lower()}.pdf": corrected,
    }
    db = storage()
    archived: dict[str, bytes] = {}
    seen: list[FiscalEvidence] = []
    checked: list[str] = []
    db.regional_pdf.side_effect = archived.get

    def save(
        _scans: list[object],
        evidence: list[FiscalEvidence],
        reviews: list[FiscalReview] | None = None,
        *,
        boc_issues: list[str],
    ) -> None:
        assert not reviews
        checked.extend(boc_issues)
        seen.extend(evidence)
        for entry in evidence:
            archived[entry.publication.boe_id] = entry.document

    db.save_fiscal_scans.side_effect = save

    def respond(request: httpx.Request) -> httpx.Response:
        value = routes[request.url.path]
        if isinstance(value, bytes):
            assert request.headers["Accept"] == "application/pdf"
            return httpx.Response(200, content=value)
        assert request.headers["Accept"] == "text/html"
        return httpx.Response(200, text=value)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert scan_canary(db, client, date(2026, 10, 1))

    assert checked == [ISSUE, "2026-197"]
    before, after = [item.publication for item in seen]
    assert before.boe_id == ORIGINAL and before.measures == []
    assert after.corrects == ORIGINAL
    assert archived[CORRECTION] == corrected
    [measure] = after.measures
    assert measure.temporary and measure.verified
    assert measure.rule.tax.valid_from == date(2026, 10, 1)
    assert measure.rule.tax.valid_until == date(2027, 1, 1)
    assert measure.rule.tax.rate == Decimal("0")
    db.record_failure.assert_not_called()


@pytest.mark.parametrize("failure", ["download", "bad_identifier", "bad_pdf"])
def test_failed_boc_document_is_recorded_without_activating_a_rule(failure: str) -> None:
    db = storage()
    requests: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        requests.append(path)
        if path == "/boc/archivo/2026/":
            assert request.url.host == httpx.URL(BOC).host
            return httpx.Response(200, text=archive(("2026/196", "2026-09-30")))
        if path.endswith("index.html"):
            return httpx.Response(
                200, text=summary(ORIGINAL, "Decreto ley 6/2026 de medidas fiscales")
            )
        if failure == "download":
            return httpx.Response(503)
        content = b"not a PDF" if failure == "bad_pdf" else boc_pdf(CORRECTION, "Dispongo:")
        return httpx.Response(200, content=content)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert scan_canary(db, client, DAY) is (failure != "download")

    assert requests == [
        "/boc/archivo/2026/",
        "/boc/2026/196/index.html",
        f"/boc/{ORIGINAL.lower()}.pdf",
    ]
    assert all(not call.args[1] for call in db.save_fiscal_scans.call_args_list)
    if failure == "download":
        call = db.record_failure.call_args
        assert call.args[:3] == (DAY, "boc_fiscal_download", ORIGINAL)
        assert all(not call.kwargs["boc_issues"] for call in db.save_fiscal_scans.call_args_list)
    else:
        db.record_failure.assert_not_called()
        [review] = [
            review
            for call in db.save_fiscal_scans.call_args_list
            if len(call.args) == 3
            for review in call.args[2]
        ]
        assert review.boe_id == ORIGINAL
        assert (
            "expected identifier" if failure == "bad_identifier" else "could not be extracted"
        ) in review.reason


def test_stopped_boc_scan_does_not_fetch_issues_or_write_progress() -> None:
    db = storage()
    stop = Event()
    stop.set()

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/boc/archivo/2026/"
        return httpx.Response(200, text=archive(("2026/196", "2026-09-30")))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert not scan_canary(db, client, DAY, stopped=stop)
    db.save_fiscal_scans.assert_not_called()
    db.record_failure.assert_not_called()

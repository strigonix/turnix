import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from importlib.metadata import version
from threading import Event
from typing import Annotated, Any, Literal
from uuid import uuid4

import httpx
from fastapi import Depends, FastAPI, Query, Request, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.exc import SQLAlchemyError

from turnix.boe import BoeClient, ingest
from turnix.config import HISTORY_START, Settings, today
from turnix.database import Database
from turnix.fiscal_ingest import ingest_fiscal
from turnix.migrations import MigrationError
from turnix.models import (
    CurrentPrices,
    ErrorDetail,
    ErrorResponse,
    Health,
    HistoricalPrices,
    TariffId,
    TaxProfile,
    TaxUse,
)
from turnix.operations import OperationCoordinator, OperationsNeedRecovery
from turnix.prices import intervals, quote
from turnix.spa import install_spa
from turnix.taxes import territory_for

LOG = logging.getLogger(__name__)
VERSION = version("turnix")
BEARER = HTTPBearer(auto_error=False, scheme_name="ApiToken")
AUTH_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {
        "model": ErrorResponse,
        "description": "Missing or invalid Bearer token",
        "headers": {"WWW-Authenticate": {"schema": {"type": "string"}}},
    },
    422: {"model": ErrorResponse, "description": "Invalid query parameters"},
    429: {
        "model": ErrorResponse,
        "description": "Token quota exceeded",
        "headers": {"Retry-After": {"schema": {"type": "integer"}}},
    },
    503: {"model": ErrorResponse, "description": "Service or tariff data unavailable"},
}


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self.detail = ErrorDetail(code=code, message=message)
        self.headers = headers


def profile_from_query(
    province_code: Annotated[str, Query(pattern=r"^(0[1-9]|[1-4][0-9]|5[0-2])$")],
    tax_use: TaxUse,
    professional_use_percent: Annotated[
        Decimal | None,
        Query(
            ge=0,
            le=100,
            max_digits=8,
            decimal_places=6,
            description="Professional-use percentage for mixed use",
        ),
    ] = None,
) -> TaxProfile:
    if professional_use_percent is not None and tax_use != TaxUse.MIXED:
        raise ApiError(422, "unexpected_percentage", "The percentage applies only to mixed use.")
    return TaxProfile(
        province_code=province_code,
        territory=territory_for(province_code),
        tax_use=tax_use,
        professional_use_percent=professional_use_percent,
    )


def ingestion_loop(database: Database, stopped: Event) -> None:
    coordinator = OperationCoordinator(database)
    operation_id = uuid4().hex
    retries = 0
    with httpx.Client(timeout=15, headers={"User-Agent": f"Turnix/{VERSION}"}) as client:
        boe = BoeClient(client)
        while not stopped.is_set():
            delay = 3600
            try:
                if not database.schema_ready():
                    stopped.wait(30)
                    continue
                coordinator.request(operation_id, "ingest", "automatic")
                try:
                    with coordinator.reserve(operation_id) as reservation:
                        if reservation is not None:
                            day = today()
                            tariffs_ok = ingest(database, boe, day, stopped)
                            reservation.heartbeat()
                            fiscal_ok = ingest_fiscal(database, boe, day, stopped)
                            reservation.successful = (
                                tariffs_ok and fiscal_ok and not stopped.is_set()
                            )
                            delay = 86400 if reservation.successful else 3600
                except OperationsNeedRecovery:
                    if retries == 0:
                        LOG.warning("BOE ingestion is waiting for operation recovery.")
                    reservation = None
                if reservation is None:
                    if retries < 60:
                        retries += 1
                        stopped.wait(60)
                        continue
                    coordinator.expire(operation_id, cancelled=stopped.is_set())
            except SQLAlchemyError, MigrationError, OSError:
                LOG.error("Database or migration archive unavailable during BOE ingestion.")
            operation_id = uuid4().hex
            retries = 0
            stopped.wait(delay)
    if retries:
        try:
            coordinator.expire(operation_id, cancelled=True)
        except SQLAlchemyError:
            LOG.warning("Could not close the queued BOE operation during shutdown.")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create the HTTP API and serve the public SPA from the same process."""
    settings = settings or Settings.from_environment()
    db = Database(settings.database_url, settings.migrations_dir)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stopped = Event()
        worker = (
            asyncio.create_task(asyncio.to_thread(ingestion_loop, db, stopped))
            if settings.auto_ingest
            else None
        )
        try:
            yield
        finally:
            stopped.set()
            if worker is not None:
                await worker
            db.engine.dispose()

    app = FastAPI(
        title="Turnix",
        version=VERSION,
        lifespan=lifespan,
        description="Official Spanish TUR gas tariffs and fiscal breakdowns. Dates use Spain's BOE "
        "publication calendar, Europe/Madrid. Decimal amounts are encoded as strings.",
    )

    @app.exception_handler(ApiError)
    async def api_error(_: Request, error: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=error.status,
            headers=error.headers,
            content=ErrorResponse(detail=error.detail).model_dump(exclude_none=True),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, error: RequestValidationError) -> JSONResponse:
        fields = sorted({".".join(str(loc) for loc in entry["loc"]) for entry in error.errors()})
        detail = ErrorDetail(
            code="invalid_query", message="Invalid query parameters.", fields=fields
        )
        return JSONResponse(status_code=422, content=ErrorResponse(detail=detail).model_dump())

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, _: SQLAlchemyError) -> JSONResponse:
        LOG.error("Database operation failed for %s.", request.url.path)
        return await api_error(request, ApiError(503, "database_unavailable", "Try again later."))

    def authorize(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Security(BEARER)],
    ) -> None:
        access = db.authorize(credentials.credentials) if credentials else None
        if access and access.allowed:
            return
        if access and access.retry_after is not None:
            raise ApiError(
                429,
                "rate_limit",
                "Token request limit exceeded.",
                {"Retry-After": str(access.retry_after)},
            )
        raise ApiError(
            401,
            "invalid_token",
            "A valid Bearer token is required.",
            {"WWW-Authenticate": "Bearer"},
        )

    @app.middleware("http")
    async def prevent_shared_cache(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        if request.url.path.startswith("/api/v1/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health/live", tags=["health"])
    def live() -> Health:
        return Health(status="ok")

    @app.get(
        "/health/ready", tags=["health"], response_model=Health, responses={503: {"model": Health}}
    )
    def ready() -> Health | JSONResponse:
        try:
            day = today()
            if (
                db.schema_ready()
                and db.complete_through() is not None
                and any(p.tariffs and p.effective_from <= day for p in db.publications())
            ):
                return Health(status="ok")
        except SQLAlchemyError:
            # Database errors make readiness fail without exposing connection details.
            pass
        return JSONResponse(status_code=503, content=Health(status="unavailable").model_dump())

    @app.get(
        "/api/v1/prices/current",
        tags=["prices"],
        dependencies=[Depends(authorize)],
        responses=AUTH_RESPONSES,
        description="Returns the latest known tariff interval that has started. If it has ended, "
        "retains the original dates and amounts and sets validity_status to expired.",
    )
    def current(profile: Annotated[TaxProfile, Depends(profile_from_query)]) -> CurrentPrices:
        day = today()
        if db.complete_through() is None:
            raise ApiError(503, "prices_unavailable", "The first BOE scan is still pending.")
        fiscal = db.fiscal_catalog()
        for pub, start, end in reversed(list(intervals(db.publications(), profile, fiscal))):
            if start > day:
                continue
            status: Literal["within_validity", "open_ended", "expired"]
            if end is None:
                status = "open_ended"
            elif day >= end:
                status = "expired"
            else:
                status = "within_validity"
            return CurrentPrices(
                as_of=day,
                tax_profile=profile,
                validity_status=status,
                prices=quote(pub, start, end, profile, fiscal=fiscal),
            )
        raise ApiError(503, "prices_unavailable", "No validated tariff interval has started.")

    @app.get(
        "/api/v1/prices/history",
        tags=["prices"],
        dependencies=[Depends(authorize)],
        responses=AUTH_RESPONSES,
        description="Returns tariff intervals intersecting the inclusive date range. "
        f"The earliest accepted start date is {HISTORY_START}.",
    )
    def history(
        profile: Annotated[TaxProfile, Depends(profile_from_query)],
        from_date: date,
        to_date: date,
        tariff: TariffId | None = None,
        page: Annotated[int, Query(ge=1, le=2000)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> HistoricalPrices:
        if not HISTORY_START <= from_date <= to_date:
            raise ApiError(
                422,
                "invalid_date_range",
                f"Choose an ordered date range beginning on or after {HISTORY_START}.",
            )
        publications = db.publications()
        if db.complete_through() is None or not publications:
            raise ApiError(503, "prices_unavailable", "No validated tariff data is available.")
        fiscal = db.fiscal_catalog()
        rows = [
            price
            for pub, start, end in reversed(list(intervals(publications, profile, fiscal)))
            if start <= to_date and (end is None or end > from_date)
            for price in quote(pub, start, end, profile, tariff, fiscal=fiscal)
        ]
        offset = (page - 1) * page_size
        return HistoricalPrices(
            from_date=from_date,
            to_date=to_date,
            tax_profile=profile,
            page=page,
            page_size=page_size,
            next_page=page + 1 if offset + page_size < len(rows) else None,
            prices=rows[offset : offset + page_size],
        )

    install_spa(app, settings)
    return app

"""Serve the compiled SPA and mediate its two read-only price queries."""

from typing import Literal

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from turnix.config import Settings
from turnix.models import CurrentPrices, HistoricalPrices
from turnix.static_web import StaticWeb

PROFILE_PARAMETERS = frozenset({"province_code", "tax_use", "professional_use_percent"})
HISTORY_PARAMETERS = PROFILE_PARAMETERS | {"from_date", "to_date", "tariff", "page", "page_size"}
ERRORS = {
    401: ("price_access_unavailable", "Price API authentication failed."),
    422: ("invalid_query", "Invalid price query."),
    429: ("rate_limit", "Price request limit exceeded."),
    503: ("prices_unavailable", "Price data is unavailable."),
}
NO_STORE = {"Cache-Control": "no-store"}


def _error(status: int, headers: dict[str, str] | None = None) -> JSONResponse:
    code, message = ERRORS[status]
    return JSONResponse(
        {"detail": {"code": code, "message": message}},
        status_code=status,
        headers=NO_STORE | (headers or {}),
    )


def install_spa(app: FastAPI, settings: Settings) -> None:
    """Add the private-to-the-SPA price routes and mount the production build if present.

    With no external API base URL the price requests go through the same ASGI app,
    including its Bearer authentication and validation.
    """

    async def prices(request: Request, view: Literal["current", "history"]) -> Response:
        params = request.query_params.multi_items()
        allowed = PROFILE_PARAMETERS if view == "current" else HISTORY_PARAMETERS
        keys = {name for name, _ in params}
        if len(params) != len(keys) or not keys <= allowed or len(request.url.query) > 1024:
            return _error(422)
        token = settings.spa_api_token
        if not token:
            return _error(503)

        upstream = settings.spa_api_base_url or "http://turnix.local"
        transport = (
            None
            if settings.spa_api_base_url
            else httpx.ASGITransport(app=app, raise_app_exceptions=False)
        )
        model = CurrentPrices if view == "current" else HistoricalPrices
        try:
            async with httpx.AsyncClient(
                base_url=upstream,
                transport=transport,
                follow_redirects=False,
                trust_env=False,
                timeout=10,
            ) as client:
                response = await client.get(
                    f"/api/v1/prices/{view}",
                    params=tuple(params),
                    headers={"Authorization": f"Bearer {token}"},
                )
            if response.status_code == 200:
                payload = model.model_validate_json(response.content).model_dump_json()
                if token in payload:
                    return _error(503)
                return Response(payload, media_type="application/json", headers=NO_STORE)
        except httpx.HTTPError, httpx.InvalidURL, ValidationError:
            return _error(503)

        status = response.status_code if response.status_code in ERRORS else 503
        retry_after = response.headers.get("Retry-After", "")
        headers = (
            {"Retry-After": retry_after}
            if status == 429 and retry_after.isascii() and retry_after.isdecimal()
            else None
        )
        return _error(status, headers)

    @app.get("/spa/prices/current", include_in_schema=False)
    async def current(request: Request) -> Response:
        return await prices(request, "current")

    @app.get("/spa/prices/history", include_in_schema=False)
    async def history(request: Request) -> Response:
        return await prices(request, "history")

    if (settings.spa_static_dir / "index.html").is_file():
        app.mount("/", StaticWeb(settings.spa_static_dir), name="frontend")

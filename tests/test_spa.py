import json
from datetime import date
from gzip import compress, decompress
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from turnix.app import create_app
from turnix.config import Settings
from turnix.database import Access, Database, Evidence
from turnix.taxes import FISCAL_CATALOG

DATABASE_URL = "mysql+pymysql://unused@localhost/unused"
TOKEN = "fake-spa-owner-token-used-only-in-tests"


def test_static_app_and_local_proxy_use_the_existing_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, evidence_2026: list[Evidence]
) -> None:
    (tmp_path / "index.html").write_text("<html><title>Turnix</title></html>", encoding="utf-8")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("void 0", encoding="utf-8")
    seen: list[str] = []

    def authorize(_: Database, token: str) -> Access:
        seen.append(token)
        return Access(token == TOKEN)

    monkeypatch.setattr(Database, "authorize", authorize)
    monkeypatch.setattr(Database, "complete_through", lambda _: date(2026, 11, 29))
    monkeypatch.setattr(Database, "fiscal_catalog", lambda _: FISCAL_CATALOG)
    monkeypatch.setattr(Database, "publications", lambda _: [e.publication for e in evidence_2026])
    monkeypatch.setattr("turnix.app.today", lambda: date(2026, 11, 29))
    settings = Settings(
        DATABASE_URL, auto_ingest=False, spa_static_dir=tmp_path, spa_api_token=TOKEN
    )
    client = TestClient(create_app(settings))
    assert "<title>Turnix</title>" in client.get("/").text
    assert client.get("/assets/app.js").text == "void 0"
    assert client.get("/health/live").status_code == 200

    params = {"province_code": "35", "tax_use": "non_fuel_or_stationary_engine"}
    direct = client.get("/api/v1/prices/current", params=params)
    assert direct.status_code == 401
    via_spa = client.get(
        "/spa/prices/current", params=params, headers={"Authorization": "Bearer visitor"}
    )
    assert seen == [TOKEN]
    assert via_spa.status_code == 200
    assert via_spa.headers["Cache-Control"] == "no-store"
    assert via_spa.json()["tax_profile"]["province_code"] == "35"
    assert TOKEN not in via_spa.text

    history = client.get(
        "/spa/prices/history",
        params=params | {"from_date": "2026-10-01", "to_date": "2026-12-01", "page_size": "1"},
    )
    assert history.status_code == 200
    assert history.json()["page_size"] == 1
    assert len(history.json()["prices"]) == 1
    assert history.json()["next_page"] == 2
    full_range = client.get(
        "/spa/prices/history",
        params={
            "province_code": "47",
            "tax_use": "non_fuel_or_stationary_engine",
            "from_date": "2024-09-01",
            "to_date": "2026-11-29",
            "page_size": "100",
            "tariff": "TUR.2",
            "page": "1",
        },
    )
    assert full_range.status_code == 200
    assert full_range.json()["page_size"] == 100
    assert {row["tariff"] for row in full_range.json()["prices"]} == {"TUR.2"}

    assert all(
        key.startswith(("/api/v1/", "/health/"))
        for key in client.get("/openapi.json").json()["paths"]
    )


@pytest.mark.parametrize(
    "query",
    [
        "province_code=35&province_code=47",
        "province_code=35&endpoint=/health/live",
        "province_code=35&page=1",
        "province_code=" + "0" * 1024,
    ],
)
def test_proxy_rejects_unsupported_queries(query: str) -> None:
    client = TestClient(create_app(Settings(DATABASE_URL, auto_ingest=False)))
    assert client.get(f"/spa/prices/current?{query}").status_code == 422
    assert client.post("/spa/prices/current").status_code == 405
    assert client.get("/spa/prices/admin").status_code == 404


def test_missing_token_does_not_disable_the_public_api() -> None:
    client = TestClient(create_app(Settings(DATABASE_URL, auto_ingest=False)))
    params = {"province_code": "35", "tax_use": "general"}
    assert client.get("/spa/prices/current", params=params).status_code == 503
    assert client.get("/api/v1/prices/current", params=params).status_code == 401


def test_remote_proxy_forwards_query_and_only_safe_response_data(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    settings = Settings(
        DATABASE_URL,
        auto_ingest=False,
        spa_api_token=TOKEN,
        spa_api_base_url="https://api.turnix.test",
    )
    real_client = httpx.AsyncClient
    params = {
        "province_code": "38",
        "tax_use": "mixed_professional_other",
        "professional_use_percent": "27.123456",
        "from_date": "2025-01-01",
        "to_date": "2025-12-31",
        "tariff": "TUR.1",
        "page": "2",
        "page_size": "3",
    }
    responses: list[httpx.Response | httpx.HTTPError] = [
        httpx.Response(
            200,
            json={
                "from_date": "2025-01-01",
                "to_date": "2025-12-31",
                "tax_profile": {
                    "province_code": "38",
                    "territory": "canary_islands",
                    "tax_use": "mixed_professional_other",
                    "professional_use_percent": "27.123456",
                },
                "page": 2,
                "page_size": 3,
                "next_page": None,
                "prices": [],
                "debug": TOKEN,
            },
        ),
        httpx.Response(429, text=TOKEN, headers={"Retry-After": "45", "Set-Cookie": TOKEN}),
        httpx.Response(401, text=TOKEN, headers={"WWW-Authenticate": TOKEN}),
        httpx.Response(422, text=TOKEN),
        httpx.Response(503, text=TOKEN),
        httpx.Response(302, headers={"Location": "https://redirect.turnix.test"}),
        httpx.Response(200, content=b"invalid upstream data"),
        httpx.ReadTimeout("upstream unavailable"),
    ]
    pending = iter(responses)

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.turnix.test"
        assert request.url.path == "/api/v1/prices/history"
        assert dict(request.url.params) == params
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert "cookie" not in request.headers
        response = next(pending)
        if isinstance(response, Exception):
            raise response
        return response

    def mock_client(**kwargs: Any) -> httpx.AsyncClient:
        assert not kwargs["trust_env"]
        assert not kwargs["follow_redirects"]
        return real_client(**(kwargs | {"transport": httpx.MockTransport(handle)}))

    monkeypatch.setattr(httpx, "AsyncClient", mock_client)
    client = TestClient(create_app(settings), headers={"Cookie": "session=visitor"})
    for status in (200, 429, 401, 422, 503, 503, 503, 503):
        result = client.get("/spa/prices/history", params=params)
        assert result.status_code == status
        assert TOKEN not in result.text
        assert TOKEN not in json.dumps(dict(result.headers))
        assert result.headers.get("Retry-After") == ("45" if status == 429 else None)
        if status == 200:
            assert result.json()["tax_profile"]["professional_use_percent"] == "27.123456"
    assert TOKEN not in repr(settings)
    assert TOKEN not in caplog.text


def test_static_build_negotiates_precompressed_assets(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<html><title>Frontend</title></html>", encoding="utf-8")
    (tmp_path / "assets").mkdir()
    path = "/assets/main-aB3de56H.js"
    asset = tmp_path / path.lstrip("/")
    original = b"console.log('frontend');" * 100
    gzip = compress(original)
    asset.write_bytes(original)
    asset.with_suffix(".js.gz").write_bytes(gzip)
    asset.with_suffix(".js.br").write_bytes(b"brotli test representation")
    settings = Settings(DATABASE_URL, auto_ingest=False, spa_static_dir=tmp_path)
    client = TestClient(create_app(settings))

    with client.stream("GET", path, headers={"Accept-Encoding": "gzip, br;q=0"}) as response:
        assert response.status_code == 200
        assert response.headers["content-encoding"] == "gzip"
        assert "javascript" in response.headers["content-type"]
        assert response.headers["vary"] == "Accept-Encoding"
        assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert decompress(b"".join(response.iter_raw())) == original
        gzip_etag = response.headers["etag"]

    head = client.head(path, headers={"Accept-Encoding": "gzip, br"})
    assert head.headers["content-encoding"] == "br"
    assert head.headers["etag"] != gzip_etag
    assert head.content == b""

    identity = client.get(path, headers={"Accept-Encoding": "identity", "If-None-Match": gzip_etag})
    assert identity.status_code == 200
    assert identity.content == original
    assert identity.headers["vary"] == "Accept-Encoding"
    assert "content-encoding" not in identity.headers
    cached = client.get(path, headers={"Accept-Encoding": "gzip", "If-None-Match": gzip_etag})
    assert cached.status_code == 304
    assert cached.headers["vary"] == "Accept-Encoding"

    assert client.get(path + ".gz").status_code == 404
    assert client.get("/").headers["cache-control"] == "no-cache"

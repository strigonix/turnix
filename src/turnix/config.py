import os
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from sqlalchemy.engine import URL

HISTORY_START = date(2008, 7, 1)
FIRST_MARKET_PRICES = date(2008, 7, 12)
BOE_START = date(2025, 12, 27)
MIGRATIONS_DIR = Path("migrations/boe")
MADRID = ZoneInfo("Europe/Madrid")


def today() -> date:
    return datetime.now(MADRID).date()


def secret(key: str) -> str | None:
    """Read a secret value or its mounted file."""
    value, filename = os.getenv(key), os.getenv(key + "_FILE")
    if not filename:
        return value or None
    if value:
        raise ValueError(f"Set only one of {key} or {key}_FILE.")
    try:
        value = Path(filename).read_text(encoding="utf-8").rstrip("\r\n")
    except (OSError, UnicodeError) as error:
        raise ValueError(f"Cannot read {key}_FILE.") from error
    if not value:
        raise ValueError(f"{key}_FILE is empty.")
    return value


def database_url(*, migration: bool) -> str:
    """Select the separate database credentials for the requested role."""
    prefix = "TURNIX_MIGRATION_" if migration else "TURNIX_"
    if url := secret(prefix + "DATABASE_URL"):
        return url
    user = os.getenv(prefix + "DB_USER")
    password = secret(prefix + "DB_PASSWORD")
    host = os.getenv("TURNIX_DB_HOST")
    name = os.getenv("TURNIX_DB_NAME")
    if not (user and password and host and name):
        raise ValueError(f"Missing database settings for {prefix}DB_USER.")
    port = os.getenv("TURNIX_DB_PORT", "3306")
    if not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError("Set TURNIX_DB_PORT to a valid port.")
    return URL.create(
        "mysql+pymysql",
        username=user,
        password=password,
        host=host,
        port=int(port),
        database=name,
        query={"charset": "utf8mb4"},
    ).render_as_string(hide_password=False)


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime configuration for the API, ingestion and public SPA."""

    database_url: str = field(repr=False)
    auto_ingest: bool = True
    migrations_dir: Path = MIGRATIONS_DIR
    spa_api_token: str | None = field(default=None, repr=False)
    spa_api_base_url: str | None = None
    spa_static_dir: Path = Path("frontend/dist")

    @classmethod
    def from_environment(cls, *, migration: bool = False, env_file: Path | None = None) -> Settings:
        """Read the configuration for the selected database role."""
        if env_file is not None and not env_file.is_file():
            raise ValueError("The environment file could not be found.")
        load_dotenv(dotenv_path=env_file or Path(".env"), interpolate=False)
        ingest = os.getenv("TURNIX_AUTO_INGEST", "true").lower() if not migration else "false"
        if ingest not in {"true", "false"}:
            raise ValueError("Set TURNIX_AUTO_INGEST to true or false.")
        return cls(
            database_url=database_url(migration=migration),
            auto_ingest=ingest == "true",
            migrations_dir=Path(os.environ.get("TURNIX_MIGRATIONS_DIR", MIGRATIONS_DIR)),
            spa_api_token=secret("TURNIX_SPA_API_TOKEN") if not migration else None,
            spa_api_base_url=os.environ.get("TURNIX_SPA_API_BASE_URL") or None,
            spa_static_dir=Path(os.environ.get("TURNIX_SPA_STATIC_DIR", "frontend/dist")),
        )

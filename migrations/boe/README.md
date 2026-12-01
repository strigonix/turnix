# BOE data revisions

The local Turnix CLI generates Alembic scripts in `versions/` and the corresponding
compressed data in `payloads/`. Include both when versioning the historical seed.
The archive contains material from BOE publications and ingestion progress.
Schema and fiscal migrations live under `src/turnix/alembic/`.
See [publishing the BOE history](../../docs/boe-archive.md) for export, import and CI.

The initial 0.5.1 revision restores the local archive covering 2008-07-01 through
2026-11-28 on a fresh database. Its data includes 65 publications and their
original XML, 59 regional tariff periods and 6,725 scanned days.

# Publishing the BOE history

Turnix keeps two Alembic histories. The application migrations define tables
and views. The BOE history records public publications and ingestion
checkpoints as data revisions. Production applies a new BOE revision with
its runtime account as soon as ingestion validates it. The API can serve
the new prices immediately, while source publication proceeds separately.

## Export from the instance that writes the public chain

Use one Turnix instance as the source for the public history. After setting
up the production deployment, that instance is the VPS. Other installations
can ingest independently and keep their local chains separate. Two different
chains cannot be joined by copying files between their revision directories.

Export from the running instance using the current Compose files:

```sh
docker compose --env-file .env --env-file versions.env exec -T turnix \
  /app/.venv/bin/turnix export-migrations > turnix-boe.tar
```

The exporter locks the BOE archive, reads the committed revision from
MariaDB's `alembic_version_boe` table and creates a snapshot of its ancestors.
It releases the lock before writing the snapshot to its caller. A revision
left on disk after a failed transaction is outside that snapshot until
MariaDB commits it. The archive contains a manifest and paired Python
wrappers and compressed BOE/BOC data. It does not contain a database dump,
environment files, API keys, or the database's operational logs.

## Import into a checkout and review

Move the export through an authenticated channel to the machine doing the
publication. From the Turnix source tree with dependencies installed:

```sh
uv run --locked turnix import-migrations turnix-boe.tar --check
uv run --locked turnix import-migrations turnix-boe.tar
git status --short -- migrations/boe
git diff --stat
```

The import checks the bundle and its declared head, the content hashes, the
canonical generated wrappers and the single sequence of parent revisions.
It does not execute wrappers or connect to a database. The checkout must be
an exact prefix of the export. An identical bundle is a no-op. A divergent
or stale export fails without rewriting the existing published files.
The default destination is `migrations/boe`; use `--archive-dir` to validate
a separate directory first. Use `turnix validate-migrations` to check a local
chain independently. The operator makes and reviews the Git commit separately.

Start from `development`, use a `feature/*` branch, and open a PR to
`development` with the added pairs in `migrations/boe`. CI enforces append-only changes, checks the archive
and replays it into a fresh MariaDB schema. Following review and merge, the
updates are public on `development`. They reach `main` and the Docker image
with the next normal application release.

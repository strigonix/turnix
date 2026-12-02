# Turnix

<p align="center">
  <a href="https://github.com/strigonix/turnix/tags"><img src="https://img.shields.io/github/v/tag/strigonix/turnix?sort=date&amp;label=version&amp;logo=github" alt="Version"></a>
  <a href="https://github.com/strigonix/turnix/actions/workflows/ci.yaml"><img src="https://github.com/strigonix/turnix/actions/workflows/ci.yaml/badge.svg?event=pull_request" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-CC%20BY--NC--SA%204.0-176349" alt="License: CC BY-NC-SA 4.0"></a>
  <a href="https://github.com/orgs/strigonix/packages/container/package/turnix"><img src="https://img.shields.io/badge/Docker-GHCR-2496ED?logo=docker&amp;logoColor=white" alt="Docker: ghcr.io/strigonix/turnix"></a>
  <a href="https://turnix.codigojose.com"><img src="https://img.shields.io/badge/website-Turnix-176349" alt="Turnix website"></a>
</p>

[Leer en castellano](README.es.md)

Turnix provides a public website and a versioned HTTP API for current and
historical Spanish TUR natural gas prices. It imports official BOE publications
and stores the supporting evidence in MariaDB. The API reports fixed prices in
EUR/customer/month and variable prices in EUR/kWh. Gross prices are available
where the applicable tax rules have been verified.

## Run locally

Install Python 3.15.2, [uv](https://docs.astral.sh/uv/) and MariaDB 11.8. For the
web frontend, also install Node.js 24 and npm. Create an empty, dedicated MariaDB
schema, a runtime account and a migration account. Run the following from the Turnix
checkout:

```sh
cp .env.example .env
cp .env.migrate.example .env.migrate
chmod 600 .env .env.migrate
uv sync --locked
```

Set `TURNIX_DB_HOST`, `TURNIX_DB_PORT`, `TURNIX_DB_NAME`, `TURNIX_DB_USER` and
`TURNIX_DB_PASSWORD` in the private `.env`. Alternatively, set
`TURNIX_DATABASE_URL` to a SQLAlchemy `mysql+pymysql` URL with its credentials
URL encoded. To initialize the schema, fill in `.env.migrate` with the same database host, port and schema,
and set `TURNIX_MIGRATION_DB_USER` and
`TURNIX_MIGRATION_DB_PASSWORD` for the one-time command. Alternatively set
`TURNIX_MIGRATION_DATABASE_URL`. Passwords and database URLs accept an
alternative `_FILE` variable pointing to a mounted secret. After migration,
create a token with the runtime account:

```sh
uv run --locked turnix --env-file .env.migrate migrate
uv run --locked turnix create-token --role user --label local-client
```

The token is displayed once in the terminal. Use `--role owner` to create the
server-side token for the public website and save it as `TURNIX_SPA_API_TOKEN`
in `.env`. Build the frontend if you want to serve the website:

```sh
npm --prefix frontend ci
npm --prefix frontend run build
uv run --locked turnix serve
```

For API-only use, run `turnix serve` without building the frontend. The default
address is `http://127.0.0.1:8000`. Use `serve --host … --port …` to change it.
The site is at `/` and the interactive API reference is at `/docs`. During
frontend development, use `npm --prefix frontend run dev` with the backend
running. Set `TURNIX_DEV_API` if it runs on a different address.

## Database accounts

Create the accounts using a database owner, then grant privileges limited to
the intended schema and client hosts. For example, using the placeholders
`turnix`, `turnix_migrator` and `client-host`:

```sql
GRANT SELECT, INSERT, UPDATE, DELETE
  ON turnix.* TO 'turnix'@'client-host';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, CREATE VIEW, DROP
  ON turnix.* TO 'turnix_migrator'@'client-host';
```

For native installations, run `uv run --locked turnix --env-file .env.migrate migrate`
before starting the API and after an upgrade that adds revisions. For Docker,
the normal `docker compose --env-file .env --env-file versions.env up -d`
runs pending migrations with the dedicated account before starting Turnix or
Admin. The Compose guide describes first-time account provisioning.
`turnix serve` checks the schema without applying DDL.
`/health/live` reports process liveness and `/health/ready` also checks
database compatibility and tariff availability. Keep both endpoints on the
internal deployment network. The SPA owner token can use
`TURNIX_SPA_API_TOKEN_FILE` as a mounted secret.

## API and price data

```sh
curl --fail-with-body -H "Authorization: Bearer ${TURNIX_API_TOKEN}" \
  'http://127.0.0.1:8000/api/v1/prices/current?province_code=47&tax_use=non_fuel_or_stationary_engine'
```

See the [HTTP contract](CONTRACT.md) and [OpenAPI document](openapi.json) for the
history query, tax profiles, quotas and errors. Domestic heating, hot water and
cooking use `non_fuel_or_stationary_engine`. The current endpoint returns the
latest known published prices and their dates. Meter rental and other
bill-specific charges are separate.

The readiness endpoint returns 503 while the initial scan or validated tariff
data is missing. For manual ingestion, set `TURNIX_AUTO_INGEST=false` and run
`uv run --locked turnix sync-boe`. To extend or rebuild historical data, see
`turnix backfill-boe --help` and the [BOE archive README](migrations/boe/README.md).

## Docker and deployment

Build the image from this checkout with `docker build -t turnix:local .`.
Deployment with MariaDB and Turnix Admin is documented in
[turnix-compose](https://github.com/strigonix/turnix-compose). The published
image is `ghcr.io/strigonix/turnix:<version>`. Compose uses copies of
both environment templates. Its migration container runs automatically at
startup and the applications wait for it to finish successfully.

The Docker build runs Vite and copies its `dist` into `/app/frontend/dist`.
Vite minifies JavaScript and CSS and generates Brotli and gzip variants for
compressible assets. The app selects the HTTP representation from
`Accept-Encoding`, keeps fingerprinted files in the browser cache and
revalidates the HTML entry point.

Run `python3 scripts/check_image.py turnix:local` to verify the image on an
empty MariaDB. On Windows, use `py -3.15 scripts/check_image.py turnix:local`
with Docker Desktop configured for Linux containers.

## Development

```sh
uv run --locked ruff format --check .
uv run --locked ruff check .
uv run --locked mypy src tests
uv run --locked pytest
uv run --locked sphinx-build -W -b html docs build/docs
npm --prefix frontend run lint
npm --prefix frontend run check
npm --prefix frontend test
npm --prefix frontend run docs
npm --prefix frontend exec -- playwright install chromium
npm --prefix frontend run test:e2e
```

Set `TURNIX_TEST_DB_URL` to an empty, disposable MariaDB schema to run the
database tests. To include the DML-only account check, set
`TURNIX_RUNTIME_TEST_DB_URL` to a second account on that same disposable
schema with the runtime grants above. Playwright uses fixtures by default. To run it against a
running site with real data, set `TURNIX_E2E_URL` and `TURNIX_E2E_LIVE=1`.
The [generated reference](https://strigonix.github.io/turnix/) contains the
backend Sphinx and frontend TypeDoc documentation.

To preview the exact GitHub Pages layout after installing both sets of
dependencies, run `python3 scripts/build_docs.py build/pages` from the repository
root. On Windows, use `py -3.15 scripts/build_docs.py build/pages`. Open
`build/pages/index.html` to choose between the backend and frontend
references.


## Branches and pull requests

CI checks code quality and requires at least 80% line coverage in both the
backend and frontend. It attaches both Cobertura reports to each pull
request's CI run, including pull requests from forks. GitHub's native
Code Quality and coverage rules apply to `main`.

- Develop improvements on `feature/**` and open a PR against `development`.
  Each feature is merged with **squash**.
- To promote a version, the code owner runs **Prepare release promotion**
  from `main`. The app takes a snapshot of `development`, dates the current
  changelog entry in UTC and opens one `release/<version>` PR to `main`.
  The code owner requests a **merge commit** after CI passes. The app removes
  the release branch after merging.
- Start critical fixes from `main` on `hotfix/**` in this repository. Open a PR
  against `main` for a **squash** merge. Bring the fix into `development`
  through a follow-up `feature/**` PR if it is still missing there.
- Both branches require PRs and passing CI. The code owner comments
  `/merge <full-head-SHA>` to merge the exact revision. For someone else's PR
  that command is the owner's approval. For the owner's own PR it is the
  merge action itself, with no separate review. A new commit needs a new command.
  Rebase merging is disabled.

The VPS publisher App is the only automated merge path. Its `migrations/*` PRs can reach `development` by squash after CI, without a human review.

Leave the current changelog entry as `unreleased` in `development`. When
preparing the next version, carry the published heading back from `main`
in the next regular PR. A direct `hotfix/**` PR includes its own dated entry.
If a PR's target branch changes, close and reopen it to run CI for the new target.

## License and data sources

Original project material is licensed under [CC BY-NC-SA 4.0 International](LICENSE).
Prices and evidence come from the [Agencia Estatal BOE](https://www.boe.es/)
under its [reuse conditions](https://www.boe.es/informacion/aviso_legal/).
See also the [test fixture sources](tests/fixtures/README.md).

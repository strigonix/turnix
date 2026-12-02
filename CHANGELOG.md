# Changelog

## 0.7.3 — 2026-12-02

- Make the MariaDB operation recovery test catch and verify the simulated
  interruption explicitly so CodeQL can follow the recovery path.

## 0.7.2 — 2026-12-02

- Preview the release merge before opening a PR and publish a signed commit
  with both branch histories and the dated changelog.
- Publish both coverage reports as CI artifacts and show the measured coverage
  for pull requests, including forks. Keep the 80% line minimum for each layer.
- Resolve Code Quality findings in readiness handling, fiscal rules and the
  MariaDB recovery test. Check explicit returns and unreachable code in CI.
- Read actual GitHub reviews to check owner approval and use native pull
  request merges. Keep automatic squash merges for the migration publisher.

## 0.7.1 — 2026-12-02

- Run pull request CI for code changes and review state changes. Cancel
  superseded runs for the same pull request. Run only CodeQL after merges to
  `development` and generate the native coverage baseline on `main` when enabled.
- Generate native coverage reports from the pull request head. Keep an
  independent 80% line coverage floor for both backend and frontend.
- Check the GitHub Pages publishing source before generating documentation.
- Prepare promotions through an App-owned `release/*` branch. Date the
  changelog automatically before opening the promotion PR, then remove the
  branch after the approved merge.

## 0.7.0 — 2026-12-01

### Added

- Added committed BOE archive exports and a validated importer that appends only
  the missing portion of the public revision chain. CI replays the archive in
  a fresh MariaDB schema and tests publication of a new tariff with DML grants.
- Added schema compatibility checks, dedicated migration credentials and support
  for mounted database credentials and SPA token files. The CLI reports the
  required schema level without contacting MariaDB.
- Added a persistent operation ledger and a shared MariaDB lock for scheduled
  ingestion, manual synchronization, backfill and migrations. An interrupted
  operation can be reviewed and resolved from the operator CLI.
- Added GitHub Actions checks for pull requests from `feature/*` to
  `development` and from `development` to `main`. The latter also checks that
  the version increases, builds the candidate image and verifies that it can
  apply both Alembic chains and seed the BOE history in an empty MariaDB.
- Added a publication workflow for `main` that verifies the image, creates a
  version tag, and publishes the image to GHCR. The initial workflow did
  not deploy the Compose stack to the VPS.
- Added CodeQL for Python and JavaScript/TypeScript and enforced an 80% line
  coverage floor per layer in pull request CI.
- Added branch route checks and an owner-controlled merge workflow that
  validates the reviewed commit and selects the merge method. CI limits
  migration PRs to the configured publisher and new canonical BOE revisions.
- Added a GitHub Pages site with Sphinx and TypeDoc references, persistent
  System, Light and Dark themes, and a footer that stays visible while
  scrolling. Links open in a new tab, including the link to the public
  Swagger UI. The first Pages deployment succeeded after configuring
  GitHub Actions as the publishing source and rerunning the failed job.

### Changed

- Compose runs pending migrations automatically at startup with the dedicated
  account. The application starts after the migration succeeds.
- Split runtime and migration environment templates. The CLI accepts an
  explicit `--env-file`, and Compose loads the migration file only for a
  one-time migration container.
- Apply schema migrations only through the explicit `turnix migrate` command.
  The service uses a DML-only account for normal operation and BOE data
  revisions. Readiness reports an incompatible or unavailable schema without
  exposing database details.
- Made the checkout self-contained by bundling the updated TURnix brand assets.
  Adopted CC BY-NC-SA 4.0 International for original project material.
- Updated the English and Spanish READMEs with current installation and
  development instructions and badges for the latest Git tag, CI, license,
  GHCR image and public website. Moved the internal runbook to Turnix Complete
  and the deployment configuration and its persistence check to Turnix Compose.
- Switched the documentation build and container verification scripts to
  Python so they can be run on Windows, macOS and Linux.
- Docker builds the production frontend from source. Vite minifies JavaScript
  and CSS and generates Brotli and gzip variants for compressible files. The
  server negotiates the encoding, caches resources with hashed filenames and
  revalidates the HTML entry point.
- Read the API version from the installed Python package metadata.

### Fixed

- Set the default BOE archive path inside the container so a standalone
  image can restore the bundled history. Tightened the Docker context to
  include schema revisions, BOE scripts and payloads while excluding local
  environment files, caches and generated artifacts.

## 0.6.0 — 2026-11-29

- Added a public Svelte site for current Spanish TUR gas prices and
  paginated historical queries by province, fiscal use, dates and tariff. A single
  query can cover the full history since July 2008.
- Added calendar heatmaps and stepped charts for fixed and variable prices, with
  exact interval tables, tax coverage, validity dates and BOE sources.
- Rounded current price displays to two decimals and made stepped charts the
  history default. Heatmaps show numeric price bands and wrap on narrow screens.
- Added verified historical gross-price coverage from July 2008 for mainland,
  Balearic and Canary Islands, including dated VAT, hydrocarbon excise and IGIC
  rules. Unverified IPSI jurisdictions remain explicitly unavailable.
- Added automatic fiscal discovery to daily BOE ingestion and historical
  backfill, with independent date checkpoints, XML evidence, and replayable
  Alembic revisions. Corrected the June 2026 VAT boundary and the pre-2013
  general hydrocarbon excise rate against the official sources.
- Added automatic Canary IGIC ingestion from the BOC and the regional INE
  fuels series. Verified the 2026 extensions and July correction, preserved
  the original PDFs, and corrected the early 2026 Canary rate to 3%.
- Added a schema migration to store resolution timestamps and notes on BOE failure records.
- Added light, dark, and system appearance options, saved in the browser.
- Served the website alongside the existing HTTP API. The server uses an owner
  token from its environment for price queries, keeping it out of the browser.
- Included the production frontend in the Docker image and documented local
  development, configuration, and quality checks.

## 0.5.1 — 2026-11-28

- Normalized BOE publications, original XML and SHA-256 evidence, tariff periods,
  and geographically scoped tariff rates in MariaDB.
- Stored tariff end dates and distinct supply products, including historical
  Canary natural gas and insular schedules that reference national prices.
- Moved tax rules and their legal sources into relational tables.
- Rebuilt the Alembic seed from the local archive. A fresh database loads the
  complete historical dataset at startup.
- Daily ingestion and historical backfill write and apply revisions in the new format.
- Removed PDF evidence and the `source.pdf_url` field from the price API. Official
  HTML and XML source links are available.

## 0.5.0 — 2026-11-26

- Added current and historical TUR.1–TUR.3 prices in the HTTP API v1.
- Current prices remain available after expiry with the original interval, amounts and an explicit validity status.
- Added daily BOE ingestion, official XML validation, MariaDB evidence and failure records.
- Added resumable BOE backfill with a configurable date from July 2008, historical
  tariff formats, and portable Alembic revisions for scan progress and tariff data.
- Added a separate schema migration for the verified fiscal catalog.
- Made the historical seed part of the source tree and reserved Compose for production deployment.
- Added dated fiscal calculations and net-only responses for unverified cases.
- Added Bearer tokens and rolling quotas, OpenAPI, and a Docker Compose deployment.

# Turnix

<p align="center">
  <a href="https://github.com/strigonix/turnix/tags"><img src="https://img.shields.io/github/v/tag/strigonix/turnix?sort=date&amp;label=version&amp;logo=github" alt="Versión"></a>
  <a href="https://github.com/strigonix/turnix/actions/workflows/ci.yaml"><img src="https://github.com/strigonix/turnix/actions/workflows/ci.yaml/badge.svg?event=pull_request" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-CC%20BY--NC--SA%204.0-176349" alt="Licencia: CC BY-NC-SA 4.0"></a>
  <a href="https://github.com/orgs/strigonix/packages/container/package/turnix"><img src="https://img.shields.io/badge/Docker-GHCR-2496ED?logo=docker&amp;logoColor=white" alt="Docker: ghcr.io/strigonix/turnix"></a>
  <a href="https://turnix.codigojose.com"><img src="https://img.shields.io/badge/website-Turnix-176349" alt="Web de Turnix"></a>
</p>

[Read in English](README.md)

Turnix ofrece una web pública y un API HTTP versionada para consultar el precio
actual y el histórico de las tarifas TUR de gas natural en España. Importa las
publicaciones oficiales del BOE y conserva las fuentes en MariaDB. Devuelve el
término fijo en €/cliente/mes y el variable en €/kWh. Los importes con impuestos
se ofrecen cuando se han verificado las reglas fiscales aplicables.

## Ejecutar en local

Instala Python 3.15.2, [uv](https://docs.astral.sh/uv/) y MariaDB 11.8. Para
compilar la web, instala también Node.js 24 y npm. Crea un esquema vacío en
MariaDB y cuentas separadas para ejecución y migración. Desde el directorio de Turnix:

```sh
cp .env.example .env
cp .env.migrate.example .env.migrate
chmod 600 .env .env.migrate
uv sync --locked
```

Configura `TURNIX_DB_HOST`, `TURNIX_DB_PORT`, `TURNIX_DB_NAME`, `TURNIX_DB_USER`
y `TURNIX_DB_PASSWORD` en el `.env` privado. Como alternativa puedes definir
`TURNIX_DATABASE_URL` con una URL de SQLAlchemy `mysql+pymysql` y codificar las
credenciales para URL. Para inicializar el esquema, indica en `.env.migrate` el mismo
host, puerto y esquema y usa
`TURNIX_MIGRATION_DB_USER` y `TURNIX_MIGRATION_DB_PASSWORD`, o
`TURNIX_MIGRATION_DATABASE_URL`. Las contraseñas y URL pueden venir de
ficheros montados mediante la variable alternativa `_FILE`.
Tras migrar, crea el token con la cuenta de ejecución:

```sh
uv run --locked turnix --env-file .env.migrate migrate
uv run --locked turnix create-token --role user --label cliente-local
```

El token se muestra una sola vez. Para habilitar las consultas desde la web
pública, crea un token con `--role owner` y guárdalo como
`TURNIX_SPA_API_TOKEN` en `.env`. Compila la web si vas a servirla:

```sh
npm --prefix frontend ci
npm --prefix frontend run build
uv run --locked turnix serve
```

Para servir solo la API basta con ejecutar `turnix serve` sin compilar la web.
La dirección por defecto es `http://127.0.0.1:8000`. Puedes cambiarla con
`serve --host … --port …`. La web está en `/` y la referencia interactiva
en `/docs`. Para desarrollar el frontal, inicia el backend y ejecuta
`npm --prefix frontend run dev`. Define `TURNIX_DEV_API` si usas otra dirección.

## Cuentas de base de datos y migraciones

Crea dos cuentas MariaDB con contraseñas distintas. La de ejecución
(`turnix` en la plantilla) atiende las consultas y escribe datos del BOE.
La migradora (`turnix_migrator`) instala las tablas, las vistas y el histórico
inicial. Como propietario de la base, concede estos permisos en el esquema
configurado. Sustituye `host_cliente` por el origen permitido de cada cuenta.

```sql
GRANT SELECT, INSERT, UPDATE, DELETE
  ON turnix.* TO 'turnix'@'host_cliente';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, CREATE VIEW, DROP
  ON turnix.* TO 'turnix_migrator'@'host_cliente';
```

**Ejecución nativa.** Tras crear el esquema y configurar `.env.migrate`,
ejecuta `uv run --locked turnix --env-file .env.migrate migrate` antes de
`serve`. Repite el comando al actualizar el código si hay revisiones
pendientes. Alembic conserva la última revisión aplicada y continúa desde ahí.

**Docker Compose.** Con los archivos de entorno y las cuentas preparados,
basta con el arranque normal:

```sh
docker compose --env-file .env --env-file versions.env up -d
```

Desde el directorio de Turnix Compose, ese comando espera a MariaDB y
ejecuta las migraciones pendientes con la cuenta de `.env.turnix-migrate`.
Turnix y Admin solo arrancan si la migración termina correctamente. Los
permisos de las cuentas se preparan una vez, durante el aprovisionamiento.
La [guía de despliegue en castellano](https://github.com/strigonix/turnix-compose/blob/main/README.es.md)
explica el orden de ese primer arranque.

`/health/live` indica que el proceso responde. `/health/ready` también
comprueba la compatibilidad del esquema y la disponibilidad de tarifas.
Mantén ambas rutas en la red interna.

## API y precios

```sh
curl --fail-with-body -H "Authorization: Bearer ${TURNIX_API_TOKEN}" \
  'http://127.0.0.1:8000/api/v1/prices/current?province_code=47&tax_use=non_fuel_or_stationary_engine'
```

El [contrato HTTP](CONTRACT.md) y el [esquema OpenAPI](openapi.json) describen las
consultas históricas, los perfiles fiscales, las cuotas y los errores. Para
calefacción, agua caliente y cocina domésticas, usa
`non_fuel_or_stationary_engine`. La consulta actual devuelve el último precio
publicado conocido y sus fechas. El alquiler del contador y otros conceptos de
la factura se calculan aparte.

La comprobación de disponibilidad devuelve 503 hasta que se completa el
primer recorrido del BOE y hay tarifas verificadas. Para controlar la ingesta
manualmente, fija `TURNIX_AUTO_INGEST=false` y ejecuta
`uv run --locked turnix sync-boe`. Para extender o reconstruir el histórico,
consulta `turnix backfill-boe --help` y el [archivo BOE](migrations/boe/README.md).

## Docker y despliegue

Compila la imagen de desarrollo con `docker build -t turnix:local .`. El
despliegue junto a MariaDB y Turnix Admin se documenta en
[Turnix Compose](https://github.com/strigonix/turnix-compose/blob/main/README.es.md). La imagen publicada
es `ghcr.io/strigonix/turnix:<versión>`. Compose usa copias de las dos
plantillas de entorno y aplica automáticamente las migraciones en el arranque.

Docker compila el frontal con Vite y copia el `dist` a `/app/frontend/dist`.
Vite minifica JavaScript y CSS y genera variantes Brotli y gzip. El servidor
las negocia con `Accept-Encoding`, permite guardar en caché los archivos con
hash y revalida el HTML al volver a la página.

Verifica la imagen en una MariaDB vacía con
`python3 scripts/check_image.py turnix:local`. En Windows, usa
`py -3.15 scripts/check_image.py turnix:local` con Docker Desktop en modo de
contenedores Linux.

## Desarrollo

Desde la raíz, ejecuta `uv run --locked ruff check .`,
`uv run --locked mypy src tests` y `uv run --locked pytest`.
Para el frontal, usa `npm --prefix frontend run lint`,
`npm --prefix frontend run check` y `npm --prefix frontend test`.
Para las pruebas de integración, define `TURNIX_TEST_DB_URL` con un esquema
vacío y desechable. La
[referencia generada](https://strigonix.github.io/turnix/) incluye la
documentación del backend y del frontal.

Con las dependencias de ambos instaladas, ejecuta
`python3 scripts/build_docs.py build/pages` desde la raíz del repositorio para
reproducir la estructura de GitHub Pages. En Windows, usa
`py -3.15 scripts/build_docs.py build/pages`. Abre `build/pages/index.html` para
elegir entre las dos referencias.


## Ramas y pull requests

CI comprueba la calidad del código y exige al menos un 80 % de cobertura
de líneas tanto en el backend como en el frontend. Adjunta ambos informes
Cobertura a la ejecución de cada PR, incluidas las de forks. Las reglas
nativas de GitHub Code Quality y cobertura se aplican en `main`.

- Desarrolla las mejoras en `feature/**` y abre una PR contra `development`.
  Cada mejora se integra con **squash**.
- Para promocionar una versión, el code owner lanza **Prepare release
  promotion** desde `main`. La App toma el estado de `development`, fecha
  en UTC la entrada de la versión y abre una PR de `release/<versión>` a
  `main`. Tras pasar CI, el code owner solicita un **commit de fusión**.
  La App elimina la rama de release después de fusionar.
- Crea las correcciones críticas desde `main` en `hotfix/**` dentro de este
  repositorio. Abre una PR contra `main` para integrarla con **squash**.
  Si el arreglo aún falta en `development`, llévalo con otra PR desde `feature/**`.
- Ambas ramas exigen PR y CI en verde. El code owner comenta
  `/merge <SHA-completo-de-la-PR>` para fusionar esa revisión. En una PR ajena
  ese comando es su aprobación. En una PR propia es la orden de fusión, sin
  revisión adicional. Un nuevo commit requiere otro comando. Rebase está
  deshabilitado como método de fusión.

La App publicadora del VPS es la única vía automática de fusión. Sus PR de `migrations/*` se integran en `development` con squash tras pasar CI, sin revisión humana.

Deja la entrada de la versión como `unreleased` en `development`. Al preparar
la siguiente versión, copia desde `main` el encabezado ya publicado en la
siguiente PR normal. Una PR directa de `hotfix/**` incluye su propia
entrada fechada. Si cambia el destino de una PR, ciérrala y vuelve a abrirla
para ejecutar la CI con el nuevo destino.

## Licencia y fuentes

El material original se distribuye bajo [CC BY-NC-SA 4.0 Internacional](LICENSE).
Los datos proceden de la [Agencia Estatal BOE](https://www.boe.es/) y se rigen
por sus [condiciones de reutilización](https://www.boe.es/informacion/aviso_legal/).

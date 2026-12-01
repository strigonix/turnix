# Turnix HTTP API v1

Turnix returns the three regulated natural gas tariffs published by Spain's BOE. The
machine-readable contract is available at `/openapi.json` and the interactive reference at
`/docs`.

| Method and route | Behavior |
| --- | --- |
| `GET /api/v1/prices/current` | Returns TUR.1–TUR.3 for the latest known interval that has started, even after it expires. |
| `GET /api/v1/prices/history` | Returns intervals intersecting the requested inclusive date bounds, newest first, optionally for one tariff. |
| `GET /health/live` | Process liveness. |
| `GET /health/ready` | Database and current dataset readiness. Returns 503 until both are available. |

Price requests require `Authorization: Bearer <token>`, a two-digit official
`province_code` (01–52) and a `tax_use` of `general`,
`non_fuel_or_stationary_engine`, `professional_industrial` or
`mixed_professional_other`. Only the mixed profile accepts
`professional_use_percent`, between 0 and 100 inclusive, with up to six decimal places. An omitted mixed percentage
returns net amounts with the corresponding gross status. An invalid supplied value returns 422.

History also requires inclusive ISO dates `from_date` and `to_date`,
accepts an optional `tariff` (TUR.1, TUR.2 or TUR.3), and paginates with `page` (from 1
to 2000) and `page_size` (default 25, maximum 100). `next_page` is null on the last page.
A single range can cover the complete history from 2008-07-01. Results return imported BOE evidence. The earliest
price resolution in the July 2008 series applies from 2008-07-12. Historical intervals
return the supported residential bands published for their date. Before October 2021,
this means the two bands covering up to 50,000 kWh/year.

Dates are local civil dates. The current date uses Europe/Madrid for the national BOE
publication calendar. An interval starts on `valid_from` and ends before `valid_until`
(null for an open interval). History intersects the filter but returns the actual interval
boundaries. Fiscal changes can split a BOE tariff interval.

The current response gives the query date in `as_of` and describes the returned interval
in `validity_status`. `within_validity` means the date falls inside a bounded interval.
`open_ended` means the interval has no recorded end date. `expired` means `as_of` is on or
after `valid_until` and the response carries the last known prices and tax breakdown for
that interval. The dates and amounts are preserved. A future tariff becomes selectable on
its start date.

Each price source includes the official BOE HTML and XML URLs. The province
selects the tax regime and the applicable historical natural gas table. The
same response schema applies to mainland and island provinces.

Prices are exact decimal strings in EUR. Fixed amounts are per customer per month and
variable amounts are per kWh. Each price includes the BOE reference, net and gross amounts,
original published variable cents per kWh and fiscal status. Gross amounts are null when
fiscal coverage cannot be verified for the selected date, territory or use. The response
also includes the breakdown, sources and validity of the rules that could be resolved.
The verified historical fiscal catalog covers mainland/Balearic prices from 2008-07-01
and Canary IGIC from the same date. Ceuta and Melilla remain net-only pending verified
IPSI rules.
No estimate of the customer's m³ conversion factor is made by the service.

Errors use a structured `detail` object with `code`, `message` and optional invalid
`fields`. Invalid or revoked credentials return 401, invalid inputs 422, a quota excess
429 and database or current dataset unavailability 503. The quota for user tokens is two
requests in any rolling hour, across both price endpoints. A 429 includes `Retry-After` in
seconds. Owner tokens are exempt. The health routes and documentation are public and health
responses report only status. Browser cross-origin access is disabled.

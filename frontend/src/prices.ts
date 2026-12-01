export type View = 'current' | 'history';
export type Tariff = 'TUR.1' | 'TUR.2' | 'TUR.3';
export type TaxUse =
  | 'general'
  | 'non_fuel_or_stationary_engine'
  | 'professional_industrial'
  | 'mixed_professional_other';

export interface Filters {
  province: string;
  taxUse: TaxUse;
  professionalPercent: string;
  tariff: '' | Tariff;
  from: string;
  to: string;
}

export interface PriceTerm {
  net: string;
  gross: string | null;
}

export interface Price {
  tariff: Tariff;
  valid_from: string;
  valid_until: string | null;
  fixed: PriceTerm;
  variable: PriceTerm;
  gross_status:
    'available' | 'professional_use_percent_required' | 'tax_rules_unverified';
  source: { boe_id: string; html_url: string };
}

export interface Current {
  as_of: string;
  validity_status: 'within_validity' | 'open_ended' | 'expired';
  prices: Price[];
}

interface HistoryPage {
  next_page: number | null;
  prices: Price[];
}

export const tariffs = ['TUR.1', 'TUR.2', 'TUR.3'] as const;
export const historyStart = '2008-07-01';
export const dayMs = 86_400_000;

const civilDay = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Europe/Madrid',
});
const calendar = new Intl.DateTimeFormat('es-ES', {
  dateStyle: 'medium',
  timeZone: 'UTC',
});

export const taxUses: Record<TaxUse, string> = {
  non_fuel_or_stationary_engine: 'Doméstico y otros usos sin carburante',
  general: 'Tipo general',
  professional_industrial: 'Profesional industrial',
  mixed_professional_other: 'Mixto: profesional y otros usos',
};

/** Return today's civil date on the BOE publication calendar. */
export function madridToday(): string {
  return civilDay.format(new Date());
}

function isIsoDate(value: string): boolean {
  const timestamp = Date.parse(value);
  return (
    /^\d{4}-\d{2}-\d{2}$/.test(value) &&
    Number.isFinite(timestamp) &&
    new Date(timestamp).toISOString().slice(0, 10) === value
  );
}

/** Validate the active filters using the limits of the price API. */
export function validate(filters: Filters, view: View): string | undefined {
  if (!/^(0[1-9]|[1-4][0-9]|5[0-2])$/.test(filters.province))
    return 'Selecciona una provincia.';
  const percent = filters.professionalPercent.trim().replace(',', '.');
  if (
    filters.taxUse === 'mixed_professional_other' &&
    percent &&
    (!/^\d{1,3}(\.\d{1,6})?$/.test(percent) || Number(percent) > 100)
  ) {
    return 'Introduce un porcentaje entre 0 y 100, con un máximo de seis decimales.';
  }
  if (view === 'history') {
    if (!isIsoDate(filters.from) || !isIsoDate(filters.to))
      return 'Introduce las dos fechas.';
    if (filters.from < historyStart || filters.from > filters.to) {
      return 'El inicio debe ser igual o posterior al 1 de julio de 2008 y anterior o igual al final.';
    }
  }
}

/** Serialize only the fields supported by the chosen endpoint. */
export function query(filters: Filters, view: View): URLSearchParams {
  const params = new URLSearchParams({
    province_code: filters.province,
    tax_use: filters.taxUse,
  });
  const percent = filters.professionalPercent.trim().replace(',', '.');
  if (filters.taxUse === 'mixed_professional_other' && percent) {
    params.set('professional_use_percent', percent);
  }
  if (view === 'history') {
    params.set('from_date', filters.from);
    params.set('to_date', filters.to);
    params.set('page_size', '100');
    if (filters.tariff) params.set('tariff', filters.tariff);
  }
  return params;
}

/** Format a decimal string for display without converting it to floating point. */
export function amount(value: string | null): string {
  return value === null ? 'No disponible' : value.replace('.', ',');
}

/** Display current prices to two decimal places with exact half-up rounding. */
export function currentAmount(value: string | null): string {
  if (value === null) return amount(value);
  const negative = value.startsWith('-');
  const [integer, fraction = ''] = (negative ? value.slice(1) : value).split(
    '.',
  );
  const cents =
    BigInt(integer + fraction.padEnd(2, '0').slice(0, 2)) +
    (fraction[2] >= '5' ? 1n : 0n);
  const digits = cents.toString().padStart(3, '0');
  return (
    (negative && cents !== 0n ? '−' : '') +
    digits.slice(0, -2) +
    ',' +
    digits.slice(-2)
  );
}

/** Format a civil date without a browser time zone shift. */
export function dateLabel(value: string): string {
  return calendar.format(new Date(value));
}

/** Explain the tax coverage attached to a price. */
export function fiscalLabel(status: Price['gross_status']): string {
  if (status === 'available') return 'Impuestos verificados';
  if (status === 'professional_use_percent_required')
    return 'Falta el porcentaje de uso profesional';
  return 'Fiscalidad sin verificar';
}

/** Error reported by the same-origin price adapter. */
export class PriceError extends Error {
  constructor(
    public readonly status: number,
    public readonly retryAfter: number | null = null,
  ) {
    super('Price request failed.');
  }
}

async function request<T>(
  view: View,
  params: URLSearchParams,
  signal: AbortSignal,
): Promise<T> {
  const response = await fetch(`/spa/prices/${view}?${params}`, { signal });
  if (!response.ok) {
    const retry = response.headers.get('Retry-After');
    throw new PriceError(
      response.status,
      retry && /^\d+$/.test(retry) ? Number(retry) : null,
    );
  }
  return (await response.json()) as T;
}

/** Fetch the latest known period for all available tariffs. */
export function getCurrent(
  filters: Filters,
  signal: AbortSignal,
): Promise<Current> {
  return request('current', query(filters, 'current'), signal);
}

/** Fetch the entire filtered history by following the API's pagination. */
export async function getHistory(
  filters: Filters,
  signal: AbortSignal,
): Promise<Price[]> {
  const params = query(filters, 'history');
  const prices: Price[] = [];
  let page = 1;
  while (true) {
    params.set('page', String(page));
    const result = await request<HistoryPage>('history', params, signal);
    prices.push(...result.prices);
    if (result.next_page === null) return prices;
    if (
      !Number.isInteger(result.next_page) ||
      result.next_page <= page ||
      result.next_page > 2000
    ) {
      throw new PriceError(503);
    }
    page = result.next_page;
  }
}

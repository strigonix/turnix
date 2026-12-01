import { amount, dayMs } from './prices';
import type { Price, Tariff } from './prices';

export type Term = 'fixed' | 'variable';
export type PriceKind = 'net' | 'gross';
export type ChartMode = 'heatmap' | 'steps';

export interface Segment {
  tariff: Tariff;
  from: number;
  until: number;
  value: string;
}

/** Clip non-null prices to the filter. Preserve gaps and exclusive validity end dates. */
export function segmentsFor(
  prices: Price[],
  from: string,
  to: string,
  today: string,
  term: Term,
  kind: PriceKind,
): Segment[] {
  const rangeStart = Date.parse(from);
  const rangeEnd = Date.parse(to) + dayMs;
  const observedThrough = Date.parse(today) + dayMs;
  return prices.flatMap((price) => {
    const value = price[term][kind];
    const start = Math.max(Date.parse(price.valid_from), rangeStart);
    const end = Math.min(
      price.valid_until === null
        ? observedThrough
        : Date.parse(price.valid_until),
      rangeEnd,
    );
    return value !== null && end > start
      ? [{ tariff: price.tariff, from: start, until: end, value }]
      : [];
  });
}

const shortDate = new Intl.DateTimeFormat('es-ES', {
  month: 'short',
  day: 'numeric',
  timeZone: 'UTC',
});
const monthYear = new Intl.DateTimeFormat('es-ES', {
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
});

/** Lay out readable dates along a time axis, from individual days to decades. */
export function timelineTicks(
  from: string,
  to: string,
): { position: number; label: string }[] {
  const start = Date.parse(from);
  const span = Date.parse(to) - start;
  const days = span / dayMs;
  const label = (time: number) => {
    if (days > 1000) return String(new Date(time).getUTCFullYear());
    return (days > 180 ? monthYear : shortDate).format(time);
  };
  const labels = new Set<string>();
  return [0, 25, 50, 75, 100].flatMap((position) => {
    const time = start + Math.round((days * position) / 100) * dayMs;
    const text = label(time);
    if (labels.has(text)) return [];
    labels.add(text);
    return [{ position, label: text }];
  });
}

export interface HeatBand {
  level: number;
  label: string;
}

/** Use one exact scale across all tariffs and dates shown for a term. */
export function heatScale(values: string[]): {
  bands: HeatBand[];
  level: (value: string) => number;
} {
  if (!values.length) return { bands: [], level: () => 1 };

  const decimals =
    Math.max(...values.map((value) => value.split('.')[1]?.length ?? 0)) + 2;
  const scaled = (value: string) => {
    const negative = value.startsWith('-');
    const [integer, fraction = ''] = (negative ? value.slice(1) : value).split(
      '.',
    );
    const digits = BigInt(integer + fraction.padEnd(decimals, '0'));
    return negative ? -digits : digits;
  };
  const numbers = values.map(scaled);
  const low = numbers.reduce((a, b) => (a < b ? a : b));
  const high = numbers.reduce((a, b) => (a > b ? a : b));
  const format = (value: bigint) => {
    const digits = (value < 0n ? -value : value)
      .toString()
      .padStart(decimals + 1, '0');
    const decimal = digits.slice(-decimals).replace(/0+$/, '');
    return amount(
      (value < 0n ? '−' : '') +
        digits.slice(0, -decimals) +
        (decimal ? '.' + decimal : ''),
    );
  };
  if (low === high)
    return { bands: [{ level: 1, label: format(low) }], level: () => 1 };

  const width = (high - low) / 4n;
  const bands = [1, 2, 3, 4].map((level) => {
    const start = low + BigInt(level - 1) * width;
    const end = start + width;
    return {
      level,
      label: `${format(start)} – ${level === 4 ? '' : '< '}${format(end)}`,
    };
  });
  return {
    bands,
    level: (value) => Math.min(4, 1 + Number((scaled(value) - low) / width)),
  };
}

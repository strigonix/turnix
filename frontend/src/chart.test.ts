import { expect, it } from 'vitest';
import { heatScale, segmentsFor, timelineTicks } from './chart';
import type { Price } from './prices';

const first: Price = {
  tariff: 'TUR.1',
  valid_from: '2025-12-28',
  valid_until: '2026-01-03',
  fixed: { net: '4.25', gross: '5.00' },
  variable: { net: '0.04325', gross: '0.04875' },
  gross_status: 'available',
  source: { boe_id: 'A', html_url: 'https://www.boe.es/' },
};

const second: Price = {
  ...first,
  valid_from: '2026-01-04',
  valid_until: null,
  fixed: { net: '4.30', gross: null },
  gross_status: 'tax_rules_unverified',
};

it('clips spans, respects exclusive ends and leaves missing days and amounts unplotted', () => {
  expect(
    segmentsFor(
      [first, second],
      '2026-01-01',
      '2026-01-10',
      '2026-01-07',
      'fixed',
      'net',
    ),
  ).toEqual([
    {
      tariff: 'TUR.1',
      from: Date.parse('2026-01-01'),
      until: Date.parse('2026-01-03'),
      value: '4.25',
    },
    {
      tariff: 'TUR.1',
      from: Date.parse('2026-01-04'),
      until: Date.parse('2026-01-08'),
      value: '4.30',
    },
  ]);
  expect(
    segmentsFor(
      [first, second],
      '2026-01-02',
      '2026-01-02',
      '2026-01-07',
      'fixed',
      'gross',
    ),
  ).toEqual([
    {
      tariff: 'TUR.1',
      from: Date.parse('2026-01-02'),
      until: Date.parse('2026-01-03'),
      value: '5.00',
    },
  ]);
  expect(
    segmentsFor(
      [first, second],
      '2026-01-03',
      '2026-01-10',
      '2026-01-07',
      'fixed',
      'gross',
    ),
  ).toEqual([]);
});

it('keeps multiyear axes legible and handles one-day intervals', () => {
  const ticks = timelineTicks('2008-07-01', '2026-11-29');
  expect(ticks).toHaveLength(5);
  expect(ticks[0]).toEqual({ position: 0, label: '2008' });
  expect(ticks.at(-1)).toEqual({ position: 100, label: '2026' });
  expect(timelineTicks('2026-11-29', '2026-11-29')).toHaveLength(1);
});

it('uses the same exact price boundaries for the legend and cell colors', () => {
  const scale = heatScale(['0.04001', '0.04005', '0.04009']);
  expect(scale.bands.map((band) => band.label)).toEqual([
    '0,04001 – < 0,04003',
    '0,04003 – < 0,04005',
    '0,04005 – < 0,04007',
    '0,04007 – 0,04009',
  ]);
  expect(['0.04001', '0.04003', '0.04005', '0.04009'].map(scale.level)).toEqual(
    [1, 2, 3, 4],
  );
  expect(heatScale(['3.120', '3.12']).bands).toEqual([
    { level: 1, label: '3,12' },
  ]);
  expect(heatScale([]).bands).toEqual([]);
  const narrow = heatScale(['0.000000001', '0.000000002']);
  expect(narrow.bands[0].label).toBe('0,000000001 – < 0,00000000125');
});

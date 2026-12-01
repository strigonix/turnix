import { describe, expect, it } from 'vitest';
import { amount, currentAmount, query, validate } from './prices';
import type { Filters } from './prices';

const filters: Filters = {
  province: '38',
  taxUse: 'mixed_professional_other',
  professionalPercent: '27,123456',
  tariff: 'TUR.2',
  from: '2024-01-01',
  to: '2024-12-31',
};

describe('price queries', () => {
  it('preserves province codes and exact fractional percentages', () => {
    expect(Object.fromEntries(query(filters, 'history'))).toEqual({
      province_code: '38',
      tax_use: 'mixed_professional_other',
      professional_use_percent: '27.123456',
      tariff: 'TUR.2',
      from_date: '2024-01-01',
      to_date: '2024-12-31',
      page_size: '100',
    });
    expect(
      Object.fromEntries(query({ ...filters, taxUse: 'general' }, 'current')),
    ).toEqual({
      province_code: '38',
      tax_use: 'general',
    });
  });

  it('allows an omitted mixed percentage and validates percent bounds and scale', () => {
    const omitted = { ...filters, professionalPercent: '' };
    expect(query(omitted, 'current').has('professional_use_percent')).toBe(
      false,
    );
    expect(validate(omitted, 'current')).toBeUndefined();
    expect(
      validate({ ...filters, professionalPercent: '100,000001' }, 'current'),
    ).toBeTruthy();
    expect(
      validate({ ...filters, professionalPercent: '5,0000001' }, 'current'),
    ).toBeTruthy();
    expect(validate(filters, 'current')).toBeUndefined();
    expect(validate({ ...filters, province: '53' }, 'current')).toBeTruthy();
  });

  it('supports the complete history and rejects invalid or reversed dates', () => {
    expect(validate(filters, 'history')).toBeUndefined();
    expect(
      validate({ ...filters, from: '2008-07-01' }, 'history'),
    ).toBeUndefined();
    expect(validate({ ...filters, to: '2023-12-31' }, 'history')).toBeTruthy();
    expect(
      validate({ ...filters, from: '2008-06-30' }, 'history'),
    ).toBeTruthy();
    expect(validate({ ...filters, to: '2024-02-30' }, 'history')).toBeTruthy();
  });

  it('formats decimals without rounding and distinguishes zero from a missing amount', () => {
    expect(amount('0.00000090012345678900')).toBe('0,00000090012345678900');
    expect(amount('0.00')).toBe('0,00');
    expect(amount(null)).toBe('No disponible');
  });
});

it.each([
  ['8', '8,00'],
  ['8.1', '8,10'],
  ['8.164999', '8,16'],
  ['8.165', '8,17'],
  ['9.995', '10,00'],
  ['0.045', '0,05'],
  ['0.0049', '0,00'],
  [null, 'No disponible'],
])('formats a current amount of %s as %s', (value, expected) => {
  expect(currentAmount(value)).toBe(expected);
});

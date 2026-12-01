import { mount, unmount } from 'svelte';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { page, userEvent } from 'vitest/browser';
import App from './App.svelte';
import type { Price } from './prices';

const price: Price = {
  tariff: 'TUR.1',
  valid_from: '2025-01-01',
  valid_until: '2025-02-01',
  fixed: { net: '4.012', gross: '4.970' },
  variable: { net: '0.04123', gross: '0.05123' },
  gross_status: 'available',
  source: {
    boe_id: 'BOE-A-2025-111',
    html_url: 'https://www.boe.es/diario_boe/txt.php?id=BOE-A-2025-111',
  },
};
let app: Record<string, unknown>;
let target: HTMLElement;

beforeEach(() => {
  target = document.createElement('main');
  document.body.append(target);
  history.replaceState(null, '', location.pathname + location.search);
  localStorage.clear();
  app = mount(App, { target });
});

afterEach(async () => {
  await unmount(app);
  target.remove();
  vi.unstubAllGlobals();
});

test('consults current prices and changes theme without losing the result', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json({
        as_of: '2025-01-31',
        validity_status: 'expired',
        prices: [price, { ...price, tariff: 'TUR.2', valid_until: null }],
      }),
    ),
  );
  const submit = page.getByRole('button', { name: 'Consultar precios' });
  await submit.click();
  await expect
    .element(page.getByRole('alert'))
    .toHaveTextContent('Selecciona una provincia');
  await page.getByLabelText('Provincia').selectOptions('38');
  await page
    .getByLabelText('Uso fiscal')
    .selectOptions('mixed_professional_other');
  await expect.element(page.getByLabelText(/Uso profesional/)).toBeVisible();
  await submit.click();
  await expect.element(page.getByText('BOE-A-2025-111').first()).toBeVisible();
  await expect
    .element(page.getByText(/La vigencia de estos precios ha terminado/))
    .toBeVisible();
  await page.getByRole('button', { name: 'Claro', exact: true }).click();
  await expect
    .element(page.getByRole('button', { name: 'Claro', exact: true }))
    .toHaveAttribute('aria-pressed', 'true');
});

test('shows price steps, the two heatmap scales, and keyboard navigation', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json({
        next_page: null,
        prices: [
          {
            ...price,
            valid_from: '2025-02-01',
            valid_until: null,
            fixed: { net: '5.10', gross: null },
          },
          price,
        ],
      }),
    ),
  );
  await page.getByRole('link', { name: 'Histórico' }).click();
  await page.getByLabelText('Provincia').selectOptions('47');
  await page.getByLabelText('Desde').fill('2025-01-01');
  await page.getByLabelText('Hasta').fill('2025-03-01');
  await page.getByRole('button', { name: 'Consultar precios' }).click();
  await expect.element(page.getByRole('table')).toBeVisible();
  const plot = page.getByRole('group', { name: /Evolución del término fijo/ });
  await plot.getByRole('button').first().click();
  await userEvent.keyboard('{End}');
  await expect.element(plot.getByRole('button').last()).toHaveFocus();
  await page.getByRole('button', { name: 'Mapa de calor' }).click();
  await expect
    .element(page.getByRole('list', { name: /Tramos de precio en €\/cliente/ }))
    .toBeVisible();
  await page.getByRole('button', { name: 'Con impuestos' }).click();
  await plot.getByRole('button').first().click();
  await userEvent.keyboard('{ArrowDown}');
  await expect.element(plot.getByRole('button').nth(1)).toHaveFocus();
});

test.each([
  [401, 'no ha autorizado'],
  [422, 'no acepta estos filtros'],
  [429, 'límite de consultas'],
  [503, 'no están disponibles'],
])(
  'reports HTTP %s when prices cannot be consulted',
  async (status, message) => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(null, {
            status,
            headers: status === 429 ? { 'Retry-After': '60' } : {},
          }),
      ),
    );
    await page.getByLabelText('Provincia').selectOptions('28');
    await page.getByRole('button', { name: 'Consultar precios' }).click();
    await expect.element(page.getByRole('alert')).toHaveTextContent(message);
  },
);

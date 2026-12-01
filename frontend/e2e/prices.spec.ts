import { expect, test } from '@playwright/test';
import type { Price } from '../src/prices';

const price: Price = {
  tariff: 'TUR.1',
  valid_from: '2026-01-01',
  valid_until: '2026-02-01',
  fixed: { net: '4.012', gross: '4.970' },
  variable: { net: '0.04123', gross: '0.05123' },
  gross_status: 'available',
  source: {
    boe_id: 'BOE-A-2026-111',
    html_url: 'https://www.boe.es/diario_boe/txt.php?id=BOE-A-2026-111',
  },
};

test('consults current prices with all tariffs, expiry and fiscal coverage', async ({
  page,
}) => {
  await page.route('**/spa/prices/current?*', async (route) => {
    const request = route.request();
    expect(request.headers().authorization).toBeUndefined();
    expect(Object.fromEntries(new URL(request.url()).searchParams)).toEqual({
      province_code: '38',
      tax_use: 'mixed_professional_other',
    });
    await route.fulfill({
      json: {
        as_of: '2026-03-01',
        validity_status: 'expired',
        prices: [
          price,
          { ...price, tariff: 'TUR.2' },
          {
            ...price,
            tariff: 'TUR.3',
            variable: { net: '0.049999', gross: null },
            gross_status: 'professional_use_percent_required',
          },
        ],
      },
    });
  });
  await page.goto('/');
  await page.getByLabel('Provincia').selectOption('38');
  await page.getByLabel('Uso fiscal').selectOption('mixed_professional_other');
  await expect(page.getByLabel('Uso profesional (%)')).toBeVisible();
  await page.getByRole('button', { name: 'Consultar precios' }).click();
  await expect(page.getByRole('article')).toHaveCount(3);
  await expect(
    page.getByText('La vigencia de estos precios ha terminado.', {
      exact: false,
    }),
  ).toBeVisible();
  await expect(page.getByRole('article').last()).toContainText(
    'Falta el porcentaje de uso profesional',
  );
  await expect(page.getByRole('article').last()).toContainText('0,05');
  await expect(page.getByRole('article').last()).toContainText('No disponible');
});

test('follows every history page and shows both charts and an accessible table on mobile', async ({
  page,
}) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const requested: string[] = [];
  await page.route('**/spa/prices/history?*', async (route) => {
    const params = new URL(route.request().url()).searchParams;
    expect(params.get('from_date')).toBe('2026-01-01');
    expect(params.get('to_date')).toBe('2026-03-01');
    expect(params.get('tariff')).toBe('TUR.1');
    const step = params.get('page')!;
    requested.push(step);
    await route.fulfill({
      json:
        step === '1'
          ? {
              next_page: 2,
              prices: [
                {
                  ...price,
                  valid_from: '2026-02-05',
                  valid_until: '2026-03-03',
                  fixed: { net: '4.24', gross: null },
                  variable: { net: '0.045', gross: null },
                  gross_status: 'tax_rules_unverified',
                },
              ],
            }
          : { next_page: null, prices: [price] },
    });
  });
  await page.goto('/#history');
  await page.getByLabel('Provincia').selectOption('47');
  await page.getByLabel('Tarifa', { exact: true }).selectOption('TUR.1');
  await page.getByLabel('Desde').fill('2026-01-01');
  await page.getByLabel('Hasta').fill('2026-03-01');
  await page.getByRole('button', { name: 'Consultar precios' }).click();
  await expect(page.getByRole('row')).toHaveCount(3);
  await expect(page.locator('.history-art')).toHaveJSProperty('complete', true);
  await expect(page.locator('.history-art')).not.toHaveJSProperty(
    'naturalWidth',
    0,
  );
  expect(requested).toEqual(['1', '2']);
  await expect(
    page.getByRole('group', { name: /Evolución del término fijo/ }),
  ).toBeVisible();
  await expect(
    page.getByRole('group', { name: /Evolución del término variable/ }),
  ).toBeVisible();
  const modes = page
    .getByRole('group', { name: 'Tipo de gráfico' })
    .getByRole('button');
  await expect(modes).toHaveText(['Escalones', 'Mapa de calor']);
  await expect(modes.first()).toHaveAttribute('aria-pressed', 'true');
  const stepChart = page.getByRole('group', {
    name: /Evolución del término fijo/,
  });
  await expect(stepChart.locator('path.step-line')).toHaveAttribute(
    'd',
    /M[^M]*M/,
  );
  expect(requested).toEqual(['1', '2']);
  await page.getByRole('button', { name: 'Mapa de calor' }).click();
  const scale = page.getByRole('list', {
    name: 'Tramos de precio en €/cliente/mes',
  });
  await expect(scale.getByRole('listitem')).toHaveCount(4);
  await expect(scale).toContainText('4,012 – < 4,069');
  await expect(scale).toContainText('4,183 – 4,24');
  const sheets = page.locator('.heatmap-sheet');
  await expect(sheets.first()).toBeVisible();
  for (const sheet of await sheets.all()) {
    expect(
      await sheet.evaluate((element) => element.scrollWidth),
    ).toBeLessThanOrEqual(
      await sheet.evaluate((element) => element.clientWidth),
    );
  }
  await page.getByRole('button', { name: 'Con impuestos' }).click();
  await expect(
    page.getByRole('button', { name: 'Con impuestos' }),
  ).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('table')).toContainText(
    'Fiscalidad sin verificar',
  );
  const timeline = page.getByRole('group', {
    name: /Evolución del término fijo/,
  });
  const firstDay = timeline.getByRole('button', { name: /4,970/ }).first();
  await firstDay.focus();
  await expect(firstDay).toBeFocused();
  await firstDay.press('ArrowDown');
  await expect(
    timeline.getByRole('button', { name: /4,970/ }).nth(1),
  ).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    375,
  );
  await page.getByRole('link', { name: 'Actuales', exact: true }).click();
  await expect(page.getByLabel('Provincia')).toHaveValue('47');
  await page.goBack();
  await expect(page.getByLabel('Desde')).toHaveValue('2026-01-01');
  await expect(page.getByLabel('Tarifa', { exact: true })).toHaveValue('TUR.1');
});

for (const [status, message] of [
  [401, 'no ha autorizado'],
  [422, 'no acepta estos filtros'],
  [429, 'límite de consultas'],
  [503, 'no están disponibles'],
] as const) {
  test(`handles a ${status} response without automatic retries`, async ({
    page,
  }) => {
    let requests = 0;
    await page.route('**/spa/prices/current?*', async (route) => {
      requests++;
      await route.fulfill({
        status,
        headers: status === 429 ? { 'Retry-After': '60' } : {},
      });
    });
    await page.goto('/');
    await page.getByRole('button', { name: 'Consultar precios' }).click();
    await expect(page.getByRole('alert')).toContainText(
      'Selecciona una provincia',
    );
    expect(requests).toBe(0);
    await page.getByLabel('Provincia').selectOption('28');
    await page.getByRole('button', { name: 'Consultar precios' }).click();
    await expect(page.getByRole('alert')).toContainText(message);
    if (status === 429)
      await expect(
        page.getByRole('button', { name: 'Consultar precios' }),
      ).toBeDisabled();
    expect(requests).toBe(1);
  });
}

test('uses the system theme until a preference is selected and remembers it', async ({
  page,
}) => {
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.goto('/');
  const html = page.locator('html');
  const brand = page.getByRole('link', { name: 'TURnix, precios actuales' });
  await expect(brand).toBeVisible();
  for (const art of await page.locator('.brand img, .empty-art').all()) {
    await expect(art).toHaveJSProperty('complete', true);
    await expect(art).not.toHaveJSProperty('naturalWidth', 0);
  }
  const favicon = await page.locator('link[rel=icon]').getAttribute('href');
  expect(
    (await page.request.get(favicon!)).headers()['content-type'],
  ).toContain('image/svg+xml');
  await expect(html).toHaveCSS('background-color', 'rgb(17, 21, 30)');
  await page.getByRole('button', { name: 'Claro', exact: true }).click();
  await expect(html).toHaveCSS('background-color', 'rgb(242, 246, 250)');
  await page.reload();
  await expect(
    page.getByRole('button', { name: 'Claro', exact: true }),
  ).toHaveAttribute('aria-pressed', 'true');
  await expect(html).toHaveCSS('background-color', 'rgb(242, 246, 250)');
  await page.getByRole('button', { name: 'Oscuro', exact: true }).click();
  await expect(html).toHaveCSS('background-color', 'rgb(17, 21, 30)');
  await page.getByRole('button', { name: 'Sistema', exact: true }).click();
  await page.emulateMedia({ colorScheme: 'light' });
  await expect(html).toHaveCSS('background-color', 'rgb(242, 246, 250)');
});

test('shows every filtered year with a common heat scale and clipped endpoints', async ({
  page,
}) => {
  let requests = 0;
  await page.route('**/spa/prices/history?*', async (route) => {
    requests++;
    await route.fulfill({
      json: {
        next_page: null,
        prices: [
          price,
          {
            ...price,
            valid_from: '2024-02-28',
            valid_until: '2024-03-02',
            fixed: { net: '3.80', gross: '4.50' },
          },
        ],
      },
    });
  });
  await page.goto('/#history');
  await page.getByLabel('Provincia').selectOption('47');
  await page.getByLabel('Desde').fill('2020-09-02');
  await page.getByLabel('Hasta').fill('2026-01-31');
  await page.getByRole('button', { name: 'Consultar precios' }).click();
  await page.getByRole('button', { name: 'Mapa de calor' }).click();
  const chart = page.getByRole('group', { name: /Evolución del término fijo/ });
  await expect(chart.getByRole('heading')).toHaveText([
    '2020',
    '2021',
    '2022',
    '2023',
    '2024',
    '2025',
    '2026',
  ]);
  const first = chart.getByRole('group', {
    name: 'Calendario de TUR.1 en 2020',
  });
  const last = chart.getByRole('group', {
    name: 'Calendario de TUR.1 en 2026',
  });
  await expect(first.locator('.heatmap-cell')).toHaveCount(121);
  await expect(last.locator('.heatmap-cell')).toHaveCount(31);
  const scale = chart
    .locator('..')
    .getByRole('list', { name: 'Tramos de precio en €/cliente/mes' });
  await expect(scale).toContainText('3,8');
  await expect(scale).toContainText('4,012');
  const calendar = chart.getByRole('group', {
    name: 'Calendario de TUR.1 en 2024',
  });
  const leapDay = calendar.getByRole('button', { name: /29 feb 2024/ });
  await leapDay.focus();
  await expect(leapDay).toHaveAccessibleName(/3,80/);
  expect(requests).toBe(1);
});

test('fits a filtered interval across September and October in one mobile calendar block', async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 812 });
  await page.route('**/spa/prices/history?*', (route) =>
    route.fulfill({
      json: {
        next_page: null,
        prices: [
          { ...price, valid_from: '2026-01-01', valid_until: '2027-01-01' },
        ],
      },
    }),
  );
  await page.goto('/#history');
  await page.getByLabel('Provincia').selectOption('47');
  await page.getByLabel('Desde').fill('2026-09-01');
  await page.getByLabel('Hasta').fill('2026-10-31');
  await page.getByRole('button', { name: 'Consultar precios' }).click();
  await page.getByRole('button', { name: 'Mapa de calor' }).click();
  const calendar = page
    .getByRole('group', { name: /Evolución del término fijo/ })
    .getByRole('group', { name: 'Calendario de TUR.1 en 2026' });
  await expect(calendar.getByRole('button')).toHaveCount(61);
  await expect(calendar.locator('.heatmap-month:visible')).toHaveText([
    'sept',
    'oct',
  ]);
  const layout = await calendar.evaluate((element) => ({
    widths: [element.scrollWidth, element.clientWidth],
    blocks: getComputedStyle(element).getPropertyValue('--blocks'),
  }));
  expect(layout.widths[0]).toBeLessThanOrEqual(layout.widths[1]);
  expect(layout.blocks.trim()).toBe('1');
});

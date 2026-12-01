import { expect, test } from '@playwright/test';

test('the compiled site consults real prices through the same FastAPI process', async ({
  page,
  request,
}) => {
  test.skip(
    process.env.TURNIX_E2E_LIVE !== '1',
    'Requires FastAPI, a configured owner token and imported BOE data.',
  );

  const direct = await request.get(
    '/api/v1/prices/current?province_code=47&tax_use=general',
  );
  expect(direct.status()).toBe(401);

  await page.goto('/');
  await page.getByLabel('Provincia').selectOption('47');
  await page.getByRole('button', { name: 'Consultar precios' }).click();
  await expect(page.getByRole('article')).toHaveCount(3);
  await expect(
    page.getByRole('article').first().getByRole('link'),
  ).toHaveAttribute('href', /^https:\/\/www\.boe\.es\//);

  await page.getByRole('link', { name: 'Histórico', exact: true }).click();
  await page.getByLabel('Provincia').selectOption('35');
  await page
    .getByRole('button', { name: 'Seleccionar todo el histórico' })
    .click();
  await expect(page.getByLabel('Desde')).toHaveValue('2008-07-01');
  await page.getByRole('button', { name: 'Consultar precios' }).click();
  await expect(
    page.getByRole('group', { name: /Evolución del término variable/ }),
  ).toBeVisible();
  await expect(page.getByRole('table')).toContainText('BOE-A-2008-11701');
});

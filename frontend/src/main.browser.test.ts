import { expect, test } from 'vitest';
import { page } from 'vitest/browser';

test('mounts the public entry point and installs its favicon', async () => {
  const target = document.createElement('div');
  target.id = 'app';
  document.body.append(target);

  await import('./main');

  await expect
    .element(page.getByRole('heading', { name: /Precios del gas TUR/ }))
    .toBeVisible();
  expect(
    document.head.querySelector('link[rel="icon"]')?.getAttribute('type'),
  ).toBe('image/svg+xml');
});

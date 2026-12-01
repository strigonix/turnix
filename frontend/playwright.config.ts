import { defineConfig, devices } from '@playwright/test';

const external = process.env.TURNIX_E2E_URL;
const baseURL = external ?? 'http://127.0.0.1:4173';

export default defineConfig({
  testDir: './e2e',
  use: { ...devices['Desktop Chrome'], timezoneId: 'Europe/Madrid', baseURL },
  webServer: external
    ? undefined
    : {
        command: 'npm run dev -- --port 4173 --strictPort',
        url: baseURL,
      },
});

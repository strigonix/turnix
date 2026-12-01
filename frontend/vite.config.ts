import { svelte } from '@sveltejs/vite-plugin-svelte';
import { defineConfig } from 'vite';
import { precompress } from './precompress.ts';

export default defineConfig({
  plugins: [svelte(), precompress()],
  build: { minify: 'oxc', cssMinify: 'lightningcss' },
  server: {
    proxy: {
      '/spa/': {
        target: process.env.TURNIX_DEV_API ?? 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
});

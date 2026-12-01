import { writeFile } from 'node:fs/promises';
import { extname, resolve } from 'node:path';
import { brotliCompressSync, constants, gzipSync } from 'node:zlib';
import type { Plugin } from 'vite';

const compressible = new Set(['.html', '.css', '.js', '.svg']);

export function precompress(): Plugin {
  return {
    name: 'precompress-static-files',
    apply: 'build',
    async writeBundle({ dir }, bundle) {
      if (!dir) return;

      for (const [name, entry] of Object.entries(bundle)) {
        if (!compressible.has(extname(name))) continue;

        const source = entry.type === 'asset' ? entry.source : entry.code;
        const contents =
          typeof source === 'string' ? Buffer.from(source) : source;
        if (contents.byteLength < 256) continue;

        const variants = {
          br: brotliCompressSync(contents, {
            params: { [constants.BROTLI_PARAM_QUALITY]: 11 },
          }),
          gz: gzipSync(contents, { level: 9 }),
        };

        for (const [suffix, bytes] of Object.entries(variants)) {
          if (bytes.byteLength < contents.byteLength) {
            await writeFile(resolve(dir, name + '.' + suffix), bytes);
          }
        }
      }
    },
  };
}

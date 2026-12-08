import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { resolve } from 'node:path';

const webSrc = resolve(process.cwd(), '../../../apps/web/src');

export default defineConfig({
  root: process.cwd(),
  plugins: [react()],
  resolve: {
    alias: {
      '@web': webSrc,
    },
  },
  build: {
    outDir: resolve(process.cwd(), '../miniapp/client'),
    emptyOutDir: true,
    sourcemap: false,
    target: 'es2020',
  },
  server: { port: 5199 },
});

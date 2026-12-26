/// <reference types="vitest" />
import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

// NovelOS v2 前端工作台配置
// - 开发代理：/api → http://127.0.0.1:<后端端口>；端口优先级
//   NOVELOS_PORT > NOVELOS_API_PORT > 18081，与 novelos/config.py 保持一致
// - 测试：vitest + jsdom
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const apiPort = env.NOVELOS_PORT || env.NOVELOS_API_PORT || '18081';

  return {
    plugins: [react()],
    server: {
      host: '127.0.0.1',
      port: 5174,
      strictPort: true,
      proxy: {
        '/api': {
          target: `http://127.0.0.1:${apiPort}`,
          changeOrigin: true,
        },
      },
    },
    test: {
      environment: 'jsdom',
      globals: true,
      setupFiles: ['./src/test/setup.ts'],
      include: ['src/**/*.test.{ts,tsx}'],
    },
  };
});

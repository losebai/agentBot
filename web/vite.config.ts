import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

export default defineConfig({
  plugins: [react()],
  server: { proxy: {
    // 保留浏览器请求的 Host，使开发代理后的管理 API 同源校验与 Origin 一致。
    '/api': { target: 'http://127.0.0.1:8080', changeOrigin: false },
    '/health': 'http://127.0.0.1:8080',
    '/dsh/manage/v1': { target: 'http://127.0.0.1:8080', changeOrigin: false },
  } },
  // 静态资源跟随 src 平铺布局，由后端统一提供并打包。
  build: { outDir: '../src/static', emptyOutDir: true },
  test: { environment: 'jsdom', setupFiles: ['./src/test-setup.ts'] },
});

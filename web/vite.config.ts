import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  base: './',
  build: { outDir: '../backend/app/webroot', emptyOutDir: true },
  server: {
    port: 5175,
    proxy: { '/api': { target: 'http://127.0.0.1:8022', changeOrigin: true } },
  },
})

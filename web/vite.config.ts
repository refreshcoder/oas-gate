import { svelte } from '@sveltejs/vite-plugin-svelte'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'
import { viteSingleFile } from 'vite-plugin-singlefile'

// gateway 的默认地址。开发时由 Vite 反代到它，前端只用同源相对路径，
// 这样无论从 localhost 还是远程域名/隧道访问都能连上。
const GATEWAY = process.env.VITE_GATEWAY || 'http://127.0.0.1:8765';

export default defineConfig({
  plugins: [tailwindcss(), svelte(), viteSingleFile()],
  build: { cssCodeSplit: false, assetsInlineLimit: 100000000 },
  server: {
    host: '0.0.0.0',
    port: 3999,
    // 面板可能通过反向代理/隧道/自定义域名访问；关闭 Vite 的 Host 白名单。
    allowedHosts: true,
    proxy: {
      // 所有 API 与 WebSocket 都走同源，避免前端拼 hostname:8765
      '/api': { target: GATEWAY, changeOrigin: true, ws: true },
    },
  },
  preview: {
    host: '0.0.0.0',
    port: 3999,
    allowedHosts: true,
  },
})

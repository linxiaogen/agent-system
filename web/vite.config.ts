import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // FastAPI 把 server/web/static 挂在 /static 下，所以资源前缀也得跟着改
  base: "/static/",
  server: {
    port: 5173,
    // dev 时把接口代理到后端，避免跨域和 cookie 问题
    proxy: { "/api": "http://127.0.0.1:8000" },
  },
  build: {
    // 直接产出到后端托管的目录，省掉"复制 dist"这一步
    outDir: "../server/web/static",
    emptyOutDir: true,
  },
});

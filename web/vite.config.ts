import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// В разработке Vite проксирует /api на сервер — браузер видит один origin, как в проде.
export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": process.env.API_URL ?? "http://localhost:8100",
    },
  },
  build: {
    sourcemap: "hidden",
  },
});

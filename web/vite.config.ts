import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// The FastAPI server serves the built files from web/dist. In development, Vite runs
// on port 5173 and forwards /api calls to FastAPI on port 8000, so cookies still work.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: { "/api": "http://127.0.0.1:8000", "/static": "http://127.0.0.1:8000" },
  },
  test: { environment: "jsdom" },
});

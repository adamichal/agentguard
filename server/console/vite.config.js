import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the console runs on :5173 and forwards /api and /healthz to the server on :8000,
// so the browser sees one origin and no CORS setting is needed. Another server: API_URL=http://host:port npm run dev
const target = process.env.API_URL || "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": target, "/healthz": target } },
});

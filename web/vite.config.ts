import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In development the UI runs on its own port and asks the API on 8000.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://127.0.0.1:8000" } },
  test: { environment: "jsdom", setupFiles: "src/setup-tests.ts" },
});

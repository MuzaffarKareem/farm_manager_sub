import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The browser opens a farm's own address (e.g. http://farm-a.localhost:5173); the Host header is
// kept so the backend finds the farm from the address.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: {
      "/api": { target: process.env.API_TARGET ?? "http://localhost:8000", changeOrigin: false },
    } },
  test: { environment: "jsdom", globals: true, setupFiles: ["./src/setupTests.ts"] },
});

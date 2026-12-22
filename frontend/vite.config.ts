import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const api = {
  "/api": { target: process.env.API_ADDRESS ?? "http://127.0.0.1:8000" },
};

export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss()],
  server: { port: 5173, strictPort: true, proxy: api },
  preview: { port: 4173, strictPort: true, proxy: api },
  build: {
    rolldownOptions: {
      // The design preview holds made-up figures, so only browser tests may build it.
      input: mode === "e2e" ? ["index.html", "design-preview.html"] : ["index.html"],
    },
    outDir: mode === "e2e" ? "dist-e2e" : "dist",
    // The chart library is this large on its own. It loads only when a chart is shown.
    chunkSizeWarningLimit: 600,
  },
}));

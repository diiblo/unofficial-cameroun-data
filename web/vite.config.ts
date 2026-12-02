import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          "vendor-maplibre": ["maplibre-gl"],
          "vendor-echarts": ["echarts"],
        },
      },
    },
  },
  server: {
    host: "0.0.0.0",
    port: 8080,
  },
});

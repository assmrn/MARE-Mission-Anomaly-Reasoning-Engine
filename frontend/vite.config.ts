import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "path";

// https://vite.dev/config/
export default defineConfig({
  base: "./",
  plugins: [react()],
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name: "map",
              test: /node_modules\/(?:@react-leaflet|leaflet|react-leaflet)\//,
            },
            {
              name: "charts",
              test: /node_modules\/(?:recharts|d3-[^/]+|victory-vendor|@reduxjs|immer|react-redux|redux|reselect)\//,
            },
            {
              name: "react",
              test: /node_modules\/(?:react|react-dom|scheduler)\//,
            },
          ],
        },
      },
    },
  },
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
});

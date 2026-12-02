import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Builds one ES module, ui/dist/index.mjs, which app.json names as ui.entry.
export default defineConfig({
  plugins: [react()],
  build: {
    lib: {
      entry: "src/index.tsx",
      formats: ["es"],
      fileName: () => "index.mjs",
    },
    rollupOptions: {
      external: ["react", "react-dom", "react/jsx-runtime", "@kirocrew/app-sdk"],
    },
    outDir: "dist",
    emptyOutDir: true,
  },
});

import { defineConfig } from "vite"
import react from "@vitejs/plugin-react"
import tailwindcss from "@tailwindcss/vite"

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // Bind every interface: inside the container localhost would only be
    // reachable from the container itself
    host: true,
    port: 5173,
    // The bind mount hides inotify events on some hosts, so hot reload needs
    // polling to notice an edit made outside the container
    watch: { usePolling: true },
  },
})

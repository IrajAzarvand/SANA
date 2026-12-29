import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const panelDir = dirname(fileURLToPath(import.meta.url))
const nodeModules = resolve(panelDir, 'node_modules')

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: [
      {
        find: /^react\/jsx-runtime$/,
        replacement: resolve(nodeModules, 'react/jsx-runtime.js'),
      },
      {
        find: /^react\/jsx-dev-runtime$/,
        replacement: resolve(nodeModules, 'react/jsx-dev-runtime.js'),
      },
      {
        find: /^react$/,
        replacement: resolve(nodeModules, 'react/index.js'),
      },
      {
        find: /^three$/,
        replacement: resolve(nodeModules, 'three/build/three.module.js'),
      },
      {
        find: /^three\/addons\/(.*)$/,
        replacement: resolve(nodeModules, 'three/examples/jsm/$1'),
      },
      {
        find: /^react-leaflet$/,
        replacement: resolve(nodeModules, 'react-leaflet/lib/index.js'),
      },
      {
        find: /^@maplibre\/maplibre-gl-leaflet$/,
        replacement: resolve(
          nodeModules,
          '@maplibre/maplibre-gl-leaflet/dist/leaflet-maplibre-gl.mjs',
        ),
      },
      {
        find: /^maplibre-gl\/(.*)$/,
        replacement: resolve(nodeModules, 'maplibre-gl/$1'),
      },
      {
        find: /^maplibre-gl$/,
        replacement: resolve(nodeModules, 'maplibre-gl/dist/maplibre-gl.mjs'),
      },
      {
        find: /^leaflet\/(.*)$/,
        replacement: resolve(nodeModules, 'leaflet/$1'),
      },
      {
        find: /^leaflet$/,
        replacement: resolve(nodeModules, 'leaflet/dist/leaflet-src.js'),
      },
    ],
  },
  server: {
    // Keep the development server private; use VS Code Remote SSH port forwarding.
    host: '127.0.0.1',
    port: 5174,
    strictPort: true,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
    fs: {
      allow: [resolve(panelDir, '..')],
    },
  },
})

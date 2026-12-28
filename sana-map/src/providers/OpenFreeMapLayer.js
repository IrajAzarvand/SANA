import { maplibreGL } from '@maplibre/maplibre-gl-leaflet';
import { setWorkerUrl } from 'maplibre-gl';
import mapLibreWorkerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
import 'maplibre-gl/dist/maplibre-gl.css';

setWorkerUrl(mapLibreWorkerUrl);

const OPENFREEMAP_STYLE_URL = 'https://tiles.openfreemap.org/styles/liberty';

/**
 * Legacy Leaflet bridge retained for the unchanged shared Leaflet module.
 * The active OpenFreeMap provider now uses the standalone MapLibre component.
 */
export function addOpenFreeMapLayer(map) {
  return maplibreGL({ style: OPENFREEMAP_STYLE_URL }).addTo(map);
}

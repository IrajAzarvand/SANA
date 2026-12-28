import { maplibreGL } from '@maplibre/maplibre-gl-leaflet';
import { setWorkerUrl } from 'maplibre-gl';
import mapLibreWorkerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
import 'maplibre-gl/dist/maplibre-gl.css';

setWorkerUrl(mapLibreWorkerUrl);

const OPENFREEMAP_STYLE_URL = 'https://tiles.openfreemap.org/styles/liberty';

/**
 * Attach the MapLibre vector-tile layer to the existing Leaflet map.
 * This module is dynamically imported only when OpenFreeMap is selected.
 */
export function addOpenFreeMapLayer(map) {
  return maplibreGL({ style: OPENFREEMAP_STYLE_URL }).addTo(map);
}

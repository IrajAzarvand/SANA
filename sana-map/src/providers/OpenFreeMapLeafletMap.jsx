import OpenStreetMapLeafletMap from './OpenStreetMapLeafletMap';

/**
 * OpenFreeMap uses MapLibre vector tiles inside the existing Leaflet map.
 * Keeping the shared Leaflet provider preserves device markers, routes and animation.
 */
export default function OpenFreeMapLeafletMap(props) {
  return <OpenStreetMapLeafletMap {...props} baseLayer="openfreemap" />;
}

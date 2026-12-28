export function resolveLiveMapProvider(provider, isSiteAdmin) {
  // The global setting is currently an admin-only preview. Other roles stay
  // on the stable OpenStreetMap provider until the new map is approved.
  return isSiteAdmin ? provider : 'leaflet-osm';
}

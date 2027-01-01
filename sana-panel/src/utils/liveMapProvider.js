export function resolveLiveMapProvider(provider, isSiteAdmin) {
  const supportedProvider = ['leaflet-osm', 'neshan-leaflet'].includes(provider)
    ? provider
    : 'leaflet-osm';
  return isSiteAdmin && supportedProvider === 'neshan-leaflet'
    ? 'neshan-leaflet'
    : 'leaflet-osm';
}

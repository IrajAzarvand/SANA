import NeshanLeafletMap from './providers/NeshanLeafletMap';
import OpenStreetMapLeafletMap from './providers/OpenStreetMapLeafletMap';
import OpenFreeMapLeafletMap from './providers/OpenFreeMapLeafletMap';
import { MAP_PROVIDER } from './config';

const providers = {
  'leaflet-osm': OpenStreetMapLeafletMap,
  'neshan-leaflet': NeshanLeafletMap,
  'openfreemap-leaflet': OpenFreeMapLeafletMap,
};

/**
 * Provider-independent map entry point.
 * The live-position API contract does not depend on the map vendor.
 */
export default function LiveDeviceMap({ positions = [], onSelectDevice, provider = MAP_PROVIDER, followPosition = false, animationDuration = 10000, routeSegments = [] }) {
  const Provider = providers[provider];

  if (!Provider) {
    return (
      <div className="flex h-full min-h-80 items-center justify-center p-6 text-center text-sm text-text-muted">
        ارائه‌دهنده نقشه انتخاب‌شده پشتیبانی نمی‌شود.
      </div>
    );
  }

  return <Provider positions={positions} onSelectDevice={onSelectDevice} followPosition={followPosition} animationDuration={animationDuration} routeSegments={routeSegments} />;
}

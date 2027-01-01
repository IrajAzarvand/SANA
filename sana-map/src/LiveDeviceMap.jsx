import { Suspense } from 'react';
import NeshanLeafletMap from './providers/NeshanLeafletMap';
import OpenStreetMapLeafletMap from './providers/OpenStreetMapLeafletMap';
import { MAP_PROVIDER } from './config';

const providers = {
  'leaflet-osm': OpenStreetMapLeafletMap,
  'neshan-leaflet': NeshanLeafletMap,
};

/**
 * Provider-independent map entry point.
 * The live-position API contract does not depend on the map vendor.
 */
export default function LiveDeviceMap({ positions = [], onSelectDevice, provider = MAP_PROVIDER, followPosition = false, animationDuration = 10000, routeSegments = [], showRouteGeometry = true }) {
  const Provider = providers[provider];

  if (!Provider) {
    return (
      <div className="flex h-full min-h-80 items-center justify-center p-6 text-center text-sm text-text-muted">
        ارائه‌دهنده نقشه انتخاب‌شده پشتیبانی نمی‌شود.
      </div>
    );
  }

  return (
    <Suspense fallback={(
      <div className="flex h-full min-h-80 items-center justify-center p-6 text-center text-sm text-text-muted">
        در حال بارگذاری نقشه…
      </div>
    )}>
      <Provider positions={positions} onSelectDevice={onSelectDevice} followPosition={followPosition} animationDuration={animationDuration} routeSegments={routeSegments} showRouteGeometry={showRouteGeometry} />
    </Suspense>
  );
}

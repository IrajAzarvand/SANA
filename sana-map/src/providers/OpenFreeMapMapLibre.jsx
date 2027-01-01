import { useCallback, useEffect, useRef, useState } from 'react';
import mapLibreWorkerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
import { createDeviceMarker3DLayer } from './deviceMarker3DLayer.js';
import { interpolateHeading } from './deviceMarker3DMath.js';
import { getFollowedMarkerTransition, getRouteCoordinatesForPosition, interpolateAlongPath } from '../markerAnimation.js';

const STYLE_URL = 'https://tiles.openfreemap.org/styles/liberty';
const DEFAULT_CENTER = [53.688, 32.4279];
const DEFAULT_ZOOM = 5;
const DEFAULT_PITCH = 55;
const DEVICE_SOURCE = 'sana-devices';
const ROUTE_SOURCE = 'sana-routes';

function hasCoordinates(position) {
  return position?.has_position === true
    && position.latitude !== null && position.latitude !== undefined && position.latitude !== ''
    && position.longitude !== null && position.longitude !== undefined && position.longitude !== ''
    && Number.isFinite(Number(position.latitude)) && Number.isFinite(Number(position.longitude))
    && Number(position.latitude) >= -90 && Number(position.latitude) <= 90
    && Number(position.longitude) >= -180 && Number(position.longitude) <= 180;
}

function toDeviceFeature(position) {
  return {
    type: 'Feature',
    id: String(position.device_id),
    geometry: {
      type: 'Point',
      coordinates: [Number(position.longitude), Number(position.latitude)],
    },
    properties: {
      deviceId: String(position.device_id),
      status: ['moving', 'stopped', 'offline'].includes(position.status) ? position.status : 'unknown',
      heading: Number.isFinite(Number(position.heading)) ? Number(position.heading) % 360 : 0,
      title: String(position.vehicle_plate || position.imei || `دستگاه ${position.device_id}`),
    },
  };
}

function toDeviceCollection(positions) {
  return {
    type: 'FeatureCollection',
    features: positions.filter(hasCoordinates).map(toDeviceFeature),
  };
}

function toRouteCollection(routeSegments) {
  return {
    type: 'FeatureCollection',
    features: routeSegments
      .filter((segment) => Array.isArray(segment.coordinates) && segment.coordinates.length >= 2)
      .map((segment) => ({
        type: 'Feature',
        properties: { color: segment.color || '#0F766E' },
        geometry: {
          type: 'LineString',
          coordinates: segment.coordinates
            .filter((point) => Array.isArray(point) && point.length >= 2)
            .map(([latitude, longitude]) => [Number(longitude), Number(latitude)])
            .filter(([longitude, latitude]) => Number.isFinite(longitude) && Number.isFinite(latitude)),
        },
      }))
      .filter((feature) => feature.geometry.coordinates.length >= 2),
  };
}

function addMapLayers(map) {
  map.addSource(DEVICE_SOURCE, {
    type: 'geojson',
    data: { type: 'FeatureCollection', features: [] },
    cluster: true,
    clusterRadius: 52,
    clusterMaxZoom: 10,
  });
  map.addSource(ROUTE_SOURCE, {
    type: 'geojson',
    data: { type: 'FeatureCollection', features: [] },
    lineMetrics: true,
  });

  map.addLayer({
    id: 'sana-route-lines',
    type: 'line',
    source: ROUTE_SOURCE,
    layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: {
      'line-color': ['get', 'color'],
      'line-width': 5,
      'line-opacity': 0.95,
    },
  });
  map.addLayer({
    id: 'sana-device-cluster-circles',
    type: 'circle',
    source: DEVICE_SOURCE,
    filter: ['has', 'point_count'],
    paint: {
      'circle-color': ['step', ['get', 'point_count'], '#0F766E', 25, '#115E59', 100, '#134E4A'],
      'circle-radius': ['step', ['get', 'point_count'], 19, 25, 23, 100, 28],
      'circle-stroke-width': 2,
      'circle-stroke-color': '#ffffff',
    },
  });
  map.addLayer({
    id: 'sana-device-cluster-count',
    type: 'symbol',
    source: DEVICE_SOURCE,
    filter: ['has', 'point_count'],
    layout: {
      'text-field': ['to-string', ['get', 'point_count_abbreviated']],
      'text-font': ['Noto Sans Bold'],
      'text-size': 13,
      'text-allow-overlap': true,
    },
    paint: { 'text-color': '#ffffff' },
  });
  map.addLayer({
    id: 'sana-device-low-zoom-fallback',
    type: 'circle',
    source: DEVICE_SOURCE,
    filter: ['!', ['has', 'point_count']],
    paint: {
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 0, 3, 10, 6],
      // Keep every individual vehicle marker white regardless of status.
      'circle-color': '#ffffff',
      'circle-stroke-color': '#64748b',
      'circle-stroke-width': 1.5,
    },
    // Keep a visible fallback until the 3D device marker is initialized.
    maxzoom: 20,
  });
  map.addLayer({
    id: 'sana-device-vehicle-hit-area',
    type: 'circle',
    source: DEVICE_SOURCE,
    filter: ['!', ['has', 'point_count']],
    paint: {
      'circle-radius': 22,
      'circle-color': '#ffffff',
      'circle-opacity': 0.01,
      'circle-stroke-opacity': 0,
    },
    minzoom: 10,
  });
}

function getFollowedPosition(positions, followPosition) {
  if (!followPosition || !positions.length) return null;
  if (followPosition === true) return positions.length === 1 ? positions[0] : null;
  return positions.find((position) => String(position.device_id) === String(followPosition)) || null;
}

function fitInitialCamera(map, maplibre, positions, routeSegments, followPosition) {
  const validPositions = positions.filter(hasCoordinates);
  const followed = getFollowedPosition(validPositions, followPosition);
  if (followed) {
    map.jumpTo({
      center: [Number(followed.longitude), Number(followed.latitude)],
      zoom: Math.max(map.getZoom(), 14),
      pitch: DEFAULT_PITCH,
    });
    return true;
  }

  // Match the Leaflet providers: when a route is available, fit the route
  // itself; otherwise fit the available device positions.
  const routePoints = followPosition ? [] : routeSegments.flatMap((segment) => (
    (segment.coordinates || [])
      .filter((point) => Array.isArray(point) && point.length >= 2)
      .map(([latitude, longitude]) => [Number(longitude), Number(latitude)])
      .filter(([longitude, latitude]) => Number.isFinite(longitude) && Number.isFinite(latitude))
  ));
  const points = routePoints.length
    ? routePoints
    : validPositions.map((position) => [Number(position.longitude), Number(position.latitude)]);
  if (!points.length) return false;

  if (points.length === 1) {
    map.jumpTo({ center: points[0], zoom: 14, pitch: DEFAULT_PITCH });
  } else {
    const bounds = points.reduce(
      (value, point) => value.extend(point),
      new maplibre.LngLatBounds(points[0], points[0]),
    );
    map.fitBounds(bounds, { padding: 48, maxZoom: 14, pitch: DEFAULT_PITCH, duration: 0 });
  }
  return true;
}

function buildPopupContent(position) {
  const root = document.createElement('div');
  root.dir = 'rtl';
  root.style.cssText = 'font-family:Tahoma,sans-serif;min-width:190px;color:#111;line-height:1.9';
  const title = document.createElement('strong');
  title.textContent = position.vehicle_plate || position.imei || `دستگاه ${position.device_id}`;
  root.appendChild(title);

  const rows = [
    ['شناسه دستگاه', position.imei || position.device_id],
    ['وضعیت', position.status === 'moving' ? 'در حرکت' : position.status === 'offline' ? 'آفلاین' : position.status === 'stopped' ? 'متوقف' : 'نامشخص'],
    ['سرعت', position.speed == null ? '—' : `${Number(position.speed).toFixed(1)} km/h`],
    ['زمان پیام دستگاه', position.device_time || 'نامشخص'],
    ['زمان دریافت Traccar', position.last_seen || 'نامشخص'],
  ];
  rows.forEach(([label, value]) => {
    const row = document.createElement('div');
    row.textContent = `${label}: ${value}`;
    root.appendChild(row);
  });

  const attributes = position.attributes && typeof position.attributes === 'object'
    && !Array.isArray(position.attributes) ? position.attributes : {};
  if (Object.keys(attributes).length) {
    const heading = document.createElement('strong');
    heading.textContent = 'Attributeهای Traccar';
    heading.style.display = 'block';
    heading.style.marginTop = '8px';
    root.appendChild(heading);
    Object.entries(attributes).forEach(([key, value]) => {
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;justify-content:space-between;gap:12px;border-bottom:1px solid #ddd;padding:2px 0';
      const name = document.createElement('span');
      name.textContent = key;
      const content = document.createElement('strong');
      content.style.overflowWrap = 'anywhere';
      content.textContent = value === null || value === undefined || value === ''
        ? 'فاقد اطلاعات'
        : typeof value === 'object' ? JSON.stringify(value) : String(value);
      row.append(name, content);
      root.appendChild(row);
    });
  }

  if (position.gps_fix_status === 'stale' || position.gps_fix_status === 'invalid') {
    const note = document.createElement('div');
    note.style.color = '#B45309';
    note.textContent = position.gps_fix_status === 'stale'
      ? 'زمان ثبت GPS قدیمی است؛ این مختصات موقعیت زنده تازه نیست.'
      : 'Fix فعلی نامعتبر است؛ آخرین مختصات معتبر نمایش داده می‌شود.';
    root.appendChild(note);
  }
  if (position.gps_update_status === 'waiting' || position.gps_update_status === 'missing' || position.gps_update_status === 'invalid' || position.playout_pending) {
    const gpsUpdateNote = document.createElement('div');
    gpsUpdateNote.style.color = position.playout_pending || position.gps_update_status === 'invalid' ? '#B45309' : '#64748B';
    gpsUpdateNote.textContent = position.gps_update_status === 'invalid'
      ? 'آخرین Fix معتبر نیست؛ مارکر از آخرین موقعیت معتبر جلوتر نمی‌رود.'
      : position.playout_pending
        ? 'موقعیت در حال آماده‌سازی برای نمایش با تأخیر کنترل‌شده است.'
        : 'موقعیت جدیدی دریافت نشده؛ مارکر در آخرین موقعیت ثابت مانده است.';
    root.appendChild(gpsUpdateNote);
  }
  const matchingNote = document.createElement('div');
  matchingNote.style.color = position.position_is_matched ? '#0F766E' : '#64748B';
  matchingNote.textContent = position.position_is_matched
    ? 'تطبیق نقشه‌ای: انجام شده'
    : 'تطبیق نقشه‌ای: انجام نشده؛ حرکت بر اساس GPS خام';
  root.appendChild(matchingNote);
  return root;
}

function centerMapOnFollowedPosition(map, position) {
  // Never interrupt an active user drag or camera gesture with live follow.
  if (typeof map.isMoving === 'function' && map.isMoving()) return;
  const latitude = Number(position?.latitude);
  const longitude = Number(position?.longitude);
  if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) return;
  const center = map.getCenter();
  if (
    !center
    || Math.abs(center.lat - latitude) > 0.00001
    || Math.abs(center.lng - longitude) > 0.00001
  ) {
    // One short camera transition per GPS refresh. Calling setCenter on every
    // animation frame repeatedly interrupts MapLibre's pointer-drag gesture.
    map.easeTo({
      center: [longitude, latitude],
      duration: 500,
      essential: true,
    });
  }
}

function animateDeviceSource(map, positions, currentPositionsRef, animationTargetsRef, frameRef, duration, followPosition, followSuspendedRef, latestFollowPositionRef, deviceMarkerLayerRef, routeSegments = []) {
  const source = map.getSource(DEVICE_SOURCE);
  const deviceMarkerLayer = deviceMarkerLayerRef?.current;
  if (!source || !deviceMarkerLayer) return;

  const valid = positions.filter(hasCoordinates);
  const targets = new Map(valid.map((position) => [String(position.device_id), position]));
  const routeByDevice = new Map(valid.map((position) => [
    String(position.device_id),
    getRouteCoordinatesForPosition(routeSegments, position),
  ]).filter(([, coordinates]) => Array.isArray(coordinates)));
  const previousTargets = animationTargetsRef.current;
  const sameTargets = previousTargets
    && previousTargets.followPosition === followPosition
    && previousTargets.positions.size === targets.size
    && [...targets].every(([id, target]) => {
      const previousTarget = previousTargets.positions.get(id);
      return previousTarget
        && Number(previousTarget.latitude) === Number(target.latitude)
        && Number(previousTarget.longitude) === Number(target.longitude);
    });
  // Poll responses often repeat the same last GPS fix while the matching
  // worker is catching up. A refreshed route shape alone is not a new marker
  // target, so keep the in-flight animation alive until a newer GPS fix arrives.
  if (sameTargets && frameRef.current !== null) return;
  if (frameRef.current !== null) {
    cancelAnimationFrame(frameRef.current);
    frameRef.current = null;
  }
  animationTargetsRef.current = { followPosition, positions: targets, routes: routeByDevice };
  const previous = currentPositionsRef.current;
  const startedAt = performance.now();
  const starts = new Map();
  targets.forEach((target, id) => {
    const old = previous.get(id);
    const isFollowed = followPosition === true
      ? valid.length === 1
      : String(followPosition) === id;
    const route = routeByDevice.get(id);
    starts.set(id, old && hasCoordinates(old) ? old : target);
  });
  const followedTarget = getFollowedPosition(valid, followPosition);
  const followedId = followedTarget ? String(followedTarget.device_id) : null;
  const followedStart = followedId ? starts.get(followedId) : null;
  const followedRoute = followedId ? routeByDevice.get(followedId) : null;
  const followedPlan = followedTarget && followedStart
    ? getFollowedMarkerTransition(
      [Number(followedStart.latitude), Number(followedStart.longitude)],
      [Number(followedTarget.latitude), Number(followedTarget.longitude)],
      followedRoute,
      Number(followedTarget.animation_duration_ms) || Number(duration) || 0,
    )
    : null;
  const needsAnimation = valid.some((target) => {
    const id = String(target.device_id);
    const start = starts.get(id);
    if (id === followedId && followedPlan?.mode === 'snap') return false;
    return (
      Number(start.latitude) !== Number(target.latitude)
      || Number(start.longitude) !== Number(target.longitude)
    );
  });
  // A snap decision applies only to the followed vehicle. Other markers
  // must keep the map's normal animation cadence rather than inheriting the
  // followed vehicle's GPS-fix interval.
  const total = Math.max(
    0,
    followedPlan && followedPlan.mode !== 'snap'
      ? followedPlan.duration
      : Number(duration) || 0,
  );
  if (!total || !previous.size || !needsAnimation) {
    if (followedTarget && !followSuspendedRef?.current) {
      centerMapOnFollowedPosition(map, followedTarget);
    }
    currentPositionsRef.current = targets;
    source.setData(toDeviceCollection(valid));
    deviceMarkerLayer.setPositions(valid);
    return;
  }

  const tick = (now) => {
    const currentFollowPosition = latestFollowPositionRef?.current ?? followPosition;
    const progress = Math.min(1, (now - startedAt) / total);
    const framePositions = valid.map((target) => {
      const id = String(target.device_id);
      const start = starts.get(id);
      const route = routeByDevice.get(id);
      const isFollowed = currentFollowPosition === true
        ? valid.length === 1
        : String(currentFollowPosition) === id;
      const followedProgress = isFollowed && followedPlan?.duration
        ? Math.min(1, (now - startedAt) / followedPlan.duration)
        : progress;
      const [latitude, longitude] = isFollowed
        ? (followedPlan?.mode === 'road'
          ? interpolateAlongPath(
            [Number(start.latitude), Number(start.longitude)],
            [Number(target.latitude), Number(target.longitude)],
            route,
            followedProgress,
          )
          : followedPlan?.mode === 'short'
            ? interpolateAlongPath(
              [Number(start.latitude), Number(start.longitude)],
              [Number(target.latitude), Number(target.longitude)],
              [],
              followedProgress,
            )
            : [Number(target.latitude), Number(target.longitude)])
        : [
          Number(start.latitude) + (Number(target.latitude) - Number(start.latitude)) * progress,
          Number(start.longitude) + (Number(target.longitude) - Number(start.longitude)) * progress,
        ];
      return {
        ...target,
        latitude,
        longitude,
        heading: interpolateHeading(start.heading, target.heading, progress),
      };
    });
    currentPositionsRef.current = new Map(framePositions.map((position) => [String(position.device_id), position]));
    source.setData(toDeviceCollection(framePositions));
    deviceMarkerLayer.setPositions(framePositions);
    const followed = getFollowedPosition(framePositions, currentFollowPosition);
    if (followed && !followSuspendedRef?.current) {
      centerMapOnFollowedPosition(map, followed);
    }
    if (progress < 1) {
      frameRef.current = requestAnimationFrame(tick);
    } else {
      currentPositionsRef.current = targets;
      frameRef.current = null;
    }
  };
  frameRef.current = requestAnimationFrame(tick);
}

export default function OpenFreeMapMapLibre({
  positions = [],
  onSelectDevice,
  followPosition = false,
  animationDuration = 10000,
  routeSegments = [],
}) {
  const containerRef = useRef(null);
  const mapRef = useRef(null);
  const maplibreRef = useRef(null);
  const deviceMarkerLayerRef = useRef(null);
  const initialCameraFitRef = useRef(false);
  const popupRef = useRef(null);
  const currentPositionsRef = useRef(new Map());
  const animationFrameRef = useRef(null);
  const animationTargetsRef = useRef(null);
  const onSelectDeviceRef = useRef(onSelectDevice);
  const [loadError, setLoadError] = useState('');
  const [mapReady, setMapReady] = useState(false);
  const [initialCameraFitted, setInitialCameraFitted] = useState(false);
  const mapReadyRef = useRef(false);
  const [hasBuildingExtrusions, setHasBuildingExtrusions] = useState(false);
  const [hasDeviceMarker, setHasDeviceMarker] = useState(false);
  const [deviceMarkerInstanceCount, setDeviceMarkerInstanceCount] = useState(0);
  const [deviceMarkerRendered, setDeviceMarkerRendered] = useState(false);
  const [cameraPitch, setCameraPitch] = useState(DEFAULT_PITCH);
  const [cameraZoom, setCameraZoom] = useState(DEFAULT_ZOOM);
  const [tilted, setTilted] = useState(true);
  const [retryToken, setRetryToken] = useState(0);
  const positionsRef = useRef(positions);
  const routeSegmentsRef = useRef(routeSegments);
  const followPositionRef = useRef(followPosition);
  const followSuspendedRef = useRef(false);
  const resumeFollowTimerRef = useRef(null);
  const manualZoomInProgressRef = useRef(false);
  const [followSuspended, setFollowSuspended] = useState(false);
  useEffect(() => {
    positionsRef.current = positions;
    routeSegmentsRef.current = routeSegments;
    followPositionRef.current = followPosition;
  }, [positions, routeSegments, followPosition]);

  useEffect(() => {
    onSelectDeviceRef.current = onSelectDevice;
  }, [onSelectDevice]);

  useEffect(() => {
    let cancelled = false;
    let map;
    let styleLoadTimer;
    const controller = new AbortController();
    setLoadError('');
    mapReadyRef.current = false;
    initialCameraFitRef.current = false;
    setInitialCameraFitted(false);
    setMapReady(false);
    setHasBuildingExtrusions(false);
    setHasDeviceMarker(false);
    setDeviceMarkerInstanceCount(0);
    setDeviceMarkerRendered(false);
    setCameraPitch(DEFAULT_PITCH);
    setCameraZoom(DEFAULT_ZOOM);
    setTilted(true);
    styleLoadTimer = window.setTimeout(() => {
      if (!cancelled && !mapReadyRef.current) {
        controller.abort();
        setLoadError('نقشه در زمان مقرر آماده نشد. اتصال اینترنت را بررسی و دوباره تلاش کنید.');
      }
    }, 20000);

    const resolveStyleResources = (style) => {
      const resolve = (value) => {
        if (typeof value !== 'string') return value;
        // Keep absolute template URLs untouched: URL() percent-encodes braces
        // used by MapLibre for {fontstack}, {range}, {z}, {x} and {y}.
        if (/^[a-z][a-z0-9+.-]*:/i.test(value) || value.startsWith('//')) return value;
        return new URL(value, STYLE_URL).toString();
      };
      if (style.glyphs) style.glyphs = resolve(style.glyphs);
      if (style.sprite) {
        style.sprite = Array.isArray(style.sprite)
          ? style.sprite.map((item) => ({ ...item, url: resolve(item.url) }))
          : resolve(style.sprite);
      }
      Object.values(style.sources || {}).forEach((source) => {
        if (source.url) source.url = resolve(source.url);
        if (Array.isArray(source.tiles)) source.tiles = source.tiles.map(resolve);
      });
      return style;
    };

    const initializeMap = async () => {
      const [maplibre] = await Promise.all([
        import('maplibre-gl'),
        import('maplibre-gl/dist/maplibre-gl.css'),
      ]);
      // Match the explicit Vite worker asset configuration used by the former
      // provider; without it production builds may fail to start MapLibre workers.
      maplibre.setWorkerUrl(mapLibreWorkerUrl);
      maplibreRef.current = maplibre;

      // Fetch and validate the style document separately. MapLibre's generic
      // "error" event also reports individual glyph/tile failures; those are
      // recoverable and must never be treated as a fatal map initialization.
      const response = await fetch(STYLE_URL, {
        signal: controller.signal,
        credentials: 'omit',
        headers: { Accept: 'application/json' },
      });
      if (!response.ok) {
        throw new Error(`OpenFreeMap style request failed with HTTP ${response.status}`);
      }
      const styleDocument = resolveStyleResources(await response.json());
      if (!styleDocument || styleDocument.version !== 8 || !Array.isArray(styleDocument.layers)) {
        throw new Error('OpenFreeMap returned an invalid MapLibre style document');
      }
      if (cancelled || !containerRef.current) return;

      map = new maplibre.Map({
        container: containerRef.current,
        style: styleDocument,
        center: DEFAULT_CENTER,
        zoom: DEFAULT_ZOOM,
        pitch: DEFAULT_PITCH,
        bearing: 0,
        canvasContextAttributes: { antialias: true },
        minPitch: 0,
        maxPitch: 75,
        maxZoom: 20,
        attributionControl: true,
        dragRotate: true,
        pitchWithRotate: true,
      });
      mapRef.current = map;
      map.addControl(new maplibre.NavigationControl({
        showCompass: true,
        showZoom: true,
        visualizePitch: true,
      }), 'top-left');

      map.on('error', (event) => {
        // Tile, sprite and glyph requests can fail independently while the
        // style and camera remain usable. Keep diagnostics without blocking
        // the whole map; the explicit style fetch above owns fatal errors.
        if (event?.error) {
          console.warn('OpenFreeMap resource request failed.', {
            message: event.error.message,
            status: event.error.status,
            url: event.error.url,
            sourceId: event.sourceId,
          });
        }
      });

      map.once('style.load', () => {
        if (cancelled) return;
        try {
          addMapLayers(map);
          const deviceMarkerLayer = createDeviceMarker3DLayer(maplibre);
          deviceMarkerLayer.onMarkerReady = () => {
            if (cancelled || mapRef.current !== map) return;
            const mapElement = containerRef.current?.parentElement;
            if (mapElement) mapElement.dataset.deviceMarkerLoaded = 'true';
            // Keep the simple dot only until the 3D device marker geometry is initialized.
            if (map.getLayer('sana-device-low-zoom-fallback')) {
              map.setLayerZoomRange('sana-device-low-zoom-fallback', 0, 10);
            }
            setHasDeviceMarker(true);
          };
          deviceMarkerLayer.onRenderStatus = ({ instanceCount, rendered }) => {
            const mapElement = containerRef.current?.parentElement;
            if (!mapElement) return;
            mapElement.dataset.deviceMarkerInstanceCount = String(instanceCount);
            mapElement.dataset.deviceMarkerRendered = rendered ? 'true' : 'false';
            setDeviceMarkerInstanceCount(instanceCount);
            setDeviceMarkerRendered(rendered);
          };
          deviceMarkerLayerRef.current = deviceMarkerLayer;
          map.addLayer(deviceMarkerLayer);
          animateDeviceSource(map, positionsRef.current, currentPositionsRef, animationTargetsRef, animationFrameRef, 0, followPositionRef.current, followSuspendedRef, followPositionRef, deviceMarkerLayerRef, routeSegmentsRef.current);
          map.getSource(ROUTE_SOURCE).setData(toRouteCollection(routeSegmentsRef.current));

          const clearFollowResumeTimer = () => {
            if (resumeFollowTimerRef.current !== null) {
              window.clearTimeout(resumeFollowTimerRef.current);
              resumeFollowTimerRef.current = null;
            }
          };
          const handleManualDragStart = () => {
            clearFollowResumeTimer();
            followSuspendedRef.current = true;
            setFollowSuspended(true);
          };
          const handleManualDragEnd = () => {
            clearFollowResumeTimer();
            resumeFollowTimerRef.current = window.setTimeout(() => {
              resumeFollowTimerRef.current = null;
              const followed = getFollowedPosition([...currentPositionsRef.current.values()], followPositionRef.current);
              if (!followed || mapRef.current !== map || map.getCanvas().isConnected === false) {
                followSuspendedRef.current = false;
                setFollowSuspended(false);
                return;
              }
              // Keep frame-by-frame camera following suspended while the
              // smooth return animation owns the camera, then resume live follow.
              map.easeTo({
                center: [Number(followed.longitude), Number(followed.latitude)],
                zoom: map.getZoom(),
                pitch: DEFAULT_PITCH,
                duration: 900,
              });
              resumeFollowTimerRef.current = window.setTimeout(() => {
                resumeFollowTimerRef.current = null;
                if (mapRef.current !== map) return;
                followSuspendedRef.current = false;
                setFollowSuspended(false);
              }, 950);
            }, 10000);
          };
          const handleManualZoomStart = () => {
            if (!initialCameraFitRef.current) return;
            manualZoomInProgressRef.current = true;
            handleManualDragStart();
          };
          const handleManualZoomEnd = () => {
            setCameraZoom(Number(map.getZoom().toFixed(2)));
            if (manualZoomInProgressRef.current) {
              manualZoomInProgressRef.current = false;
              handleManualDragEnd();
            }
          };
          map.on('zoomstart', handleManualZoomStart);
          map.on('zoomend', handleManualZoomEnd);
          map.on('dragstart', handleManualDragStart);
          map.on('drag', () => {
            const container = containerRef.current?.parentElement;
            if (container) {
              const dragMoves = Number(container.dataset.manualDragMoves || 0) + 1;
              container.dataset.manualDragMoves = String(dragMoves);
            }
          });
          map.on('dragend', handleManualDragEnd);
          map.on('click', 'sana-device-cluster-circles', (event) => {
            const feature = event.features?.[0];
            if (!feature) return;
            const clusterId = feature.properties.cluster_id;
            map.getSource(DEVICE_SOURCE).getClusterExpansionZoom(clusterId, (error, zoom) => {
              if (error || !Number.isFinite(zoom)) return;
              map.easeTo({ center: feature.geometry.coordinates, zoom });
            });
          });
          const handleVehicleClick = (event) => {
            const feature = event.features?.[0];
            if (!feature) return;
            const position = currentPositionsRef.current.get(String(feature.properties.deviceId));
            if (!position) return;
            onSelectDeviceRef.current?.(position.device_id);
            popupRef.current?.remove();
            popupRef.current = new maplibre.Popup({ closeButton: true, closeOnClick: true, maxWidth: '280px' })
              .setLngLat([Number(position.longitude), Number(position.latitude)])
              .setDOMContent(buildPopupContent(position))
              .addTo(map);
          };
          map.on('click', 'sana-device-vehicle-hit-area', handleVehicleClick);
          map.on('click', 'sana-device-low-zoom-fallback', handleVehicleClick);
          map.on('click', (event) => {
            const features = map.queryRenderedFeatures(event.point, {
              layers: ['sana-device-cluster-circles', 'sana-device-vehicle-hit-area', 'sana-device-low-zoom-fallback'],
            });
            if (!features.length) onSelectDeviceRef.current?.(null);
          });
          ['sana-device-cluster-circles', 'sana-device-vehicle-hit-area', 'sana-device-low-zoom-fallback'].forEach((layer) => {
            map.on('mouseenter', layer, () => { map.getCanvas().style.cursor = 'pointer'; });
            map.on('mouseleave', layer, () => { map.getCanvas().style.cursor = ''; });
          });
          map.on('pitchend', () => {
            setCameraPitch(Math.round(map.getPitch()));
            setTilted(map.getPitch() > 15);
          });
          initialCameraFitRef.current = fitInitialCamera(
            map,
            maplibre,
            positionsRef.current,
            routeSegmentsRef.current,
            followPositionRef.current,
          );
          setInitialCameraFitted(initialCameraFitRef.current);
          setCameraZoom(Number(map.getZoom().toFixed(2)));
          window.clearTimeout(styleLoadTimer);
          setLoadError('');
          mapReadyRef.current = true;
          setHasBuildingExtrusions(map.getStyle().layers.some((layer) => layer.type === 'fill-extrusion'));
          setMapReady(true);
        } catch (error) {
          if (styleLoadTimer) window.clearTimeout(styleLoadTimer);
          console.error('Failed to finish OpenFreeMap layer initialization.', error);
          setLoadError('راه‌اندازی لایه‌های نقشه OpenFreeMap ناموفق بود.');
        }
      });
    };

    initializeMap().catch((error) => {
      if (styleLoadTimer) window.clearTimeout(styleLoadTimer);
      if (!cancelled && error?.name !== 'AbortError') {
        console.error('Failed to initialize the OpenFreeMap MapLibre map.', error);
        setLoadError('بارگذاری سبک اصلی نقشه OpenFreeMap ناموفق بود. اتصال اینترنت را بررسی و دوباره تلاش کنید.');
      }
    });

    return () => {
      cancelled = true;
      controller.abort();
      if (styleLoadTimer) window.clearTimeout(styleLoadTimer);
      if (animationFrameRef.current !== null) cancelAnimationFrame(animationFrameRef.current);
      if (resumeFollowTimerRef.current !== null) window.clearTimeout(resumeFollowTimerRef.current);
      resumeFollowTimerRef.current = null;
      followSuspendedRef.current = false;
      manualZoomInProgressRef.current = false;
      popupRef.current?.remove();
      popupRef.current = null;
      map?.remove();
      deviceMarkerLayerRef.current = null;
      mapRef.current = null;
      maplibreRef.current = null;
      initialCameraFitRef.current = false;
      currentPositionsRef.current.clear();
      animationTargetsRef.current = null;
    };
  // Map creation is intentionally isolated from live position updates.
  }, [retryToken]);

  useEffect(() => {
    const map = mapRef.current;
    if (!mapReadyRef.current || !map?.getSource(DEVICE_SOURCE)) return;
    animateDeviceSource(map, positions, currentPositionsRef, animationTargetsRef, animationFrameRef, animationDuration, followPositionRef.current, followSuspendedRef, followPositionRef, deviceMarkerLayerRef, routeSegments);
  }, [positions, animationDuration, routeSegments]);

  useEffect(() => {
    const source = mapRef.current?.getSource(ROUTE_SOURCE);
    if (source) source.setData(toRouteCollection(routeSegments));
  }, [routeSegments]);

  // Live maps can mount before their first GPS update arrives. Fit once when
  // the first usable position or route becomes available after style loading.
  useEffect(() => {
    const map = mapRef.current;
    const maplibre = maplibreRef.current;
    if (!map || !maplibre || !mapReadyRef.current || !map.getSource(DEVICE_SOURCE) || initialCameraFitRef.current) return;
    initialCameraFitRef.current = fitInitialCamera(
      map,
      maplibre,
      positions,
      routeSegments,
      followPosition,
    );
    if (initialCameraFitRef.current) setInitialCameraFitted(true);
  }, [positions, routeSegments, followPosition]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReadyRef.current || followSuspendedRef.current) return;
    const followed = getFollowedPosition([...currentPositionsRef.current.values()], followPosition);
    if (!followed) return;
    map.easeTo({
      center: [Number(followed.longitude), Number(followed.latitude)],
      zoom: map.getZoom(),
      pitch: DEFAULT_PITCH,
      duration: 300,
    });
  }, [followPosition]);

  const setCameraTilt = useCallback((nextTilted) => {
    setTilted(nextTilted);
    mapRef.current?.easeTo({
      pitch: nextTilted ? DEFAULT_PITCH : 0,
      duration: 450,
    });
  }, []);

  const resetCamera = useCallback(() => {
    // Reset means a true top-down view; the user can re-enable the 3D tilt
    // explicitly with the adjacent camera toggle.
    setTilted(false);
    mapRef.current?.easeTo({
      bearing: 0,
      pitch: 0,
      duration: 450,
    });
  }, []);

  return (
    <div className="relative h-full min-h-80 w-full overflow-hidden" data-map-ready={mapReady ? "true" : "false"} data-initial-camera-fitted={initialCameraFitted ? "true" : "false"} data-camera-pitch={cameraPitch} data-camera-zoom={cameraZoom} data-building-extrusions={hasBuildingExtrusions ? "true" : "false"} data-device-marker={hasDeviceMarker ? "true" : "loading"} data-device-marker-count={positions.filter(hasCoordinates).length} data-device-marker-instance-count={deviceMarkerInstanceCount} data-device-marker-rendered={deviceMarkerRendered ? "true" : "false"} data-follow-suspended={followSuspended ? "true" : "false"}>
      <div ref={containerRef} className="absolute inset-0 h-full w-full" />
      <div data-testid="openfreemap-camera-controls" className="absolute right-3 top-1/2 z-20 flex -translate-y-1/2 flex-col gap-2">
        <button
          type="button"
          disabled={!mapReady}
          onClick={() => setCameraTilt(!tilted)}
          className="rounded-lg border border-white/30 bg-slate-900/85 px-3 py-2 text-xs font-medium text-white shadow-lg backdrop-blur transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {tilted ? 'نمای عمودی' : 'نمای مایل سه‌بعدی'}
        </button>
        <button
          type="button"
          disabled={!mapReady}
          onClick={resetCamera}
          className="rounded-lg border border-white/30 bg-slate-900/85 px-3 py-2 text-xs font-medium text-white shadow-lg backdrop-blur transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
        >
          بازنشانی دوربین
        </button>
      </div>
      {!mapReady && !loadError && (
        <div data-testid="openfreemap-loading" aria-live="polite" className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center bg-bg-elevated/55 p-6 text-center text-sm text-text-secondary backdrop-blur-[1px]">
          در حال بارگذاری نقشه سه‌بعدی…
        </div>
      )}
      {loadError && (
        <div data-testid="openfreemap-load-error" className="absolute inset-0 z-20 flex items-center justify-center bg-bg-elevated/95 p-6 text-center">
          <div className="max-w-lg">
            <div className="mb-2 text-sm font-semibold text-text-primary">نقشه در دسترس نیست</div>
            <p className="text-sm text-text-secondary">{loadError}</p>
            <button
              type="button"
              onClick={() => { setLoadError(''); setRetryToken((value) => value + 1); }}
              className="mt-4 rounded-lg border border-border-base bg-bg-base px-4 py-2 text-xs font-medium text-text-primary transition hover:bg-bg-elevated"
            >
              تلاش دوباره برای بارگذاری نقشه
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

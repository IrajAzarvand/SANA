import { useCallback, useEffect, useRef, useState } from 'react';
import mapLibreWorkerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
import { closeCounterClockwiseRing } from './vehicleModelGeometry.js';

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

const DEVICE_MODEL_SOURCE = 'sana-device-models';

function vehicleModelFeature(position, component, shape, base, height, color, zoom) {
  const latitude = Number(position.latitude);
  const longitude = Number(position.longitude);
  const heading = (Number(position.heading) || 0) * Math.PI / 180;
  const cosHeading = Math.cos(heading);
  const sinHeading = Math.sin(heading);
  const longitudeScale = 111320 * Math.max(0.01, Math.cos(latitude * Math.PI / 180));
  const metersPerPixel = 156543.03392 * Math.max(0.01, Math.cos(latitude * Math.PI / 180)) / (2 ** zoom);
  const modelScale = (32 * metersPerPixel) / 4.4;
  const ring = closeCounterClockwiseRing(shape.map(([x, y]) => {
    const east = x * modelScale * cosHeading + y * modelScale * sinHeading;
    const north = -x * modelScale * sinHeading + y * modelScale * cosHeading;
    return [longitude + east / longitudeScale, latitude + north / 111320];
  }));
  return {
    type: 'Feature',
    id: `${position.device_id}-${component}`,
    properties: {
      deviceId: String(position.device_id),
      component,
      status: ['moving', 'stopped', 'offline'].includes(position.status) ? position.status : 'unknown',
      base: base * modelScale,
      height: height * modelScale,
      color,
    },
    geometry: { type: 'Polygon', coordinates: [ring] },
  };
}

function toVehicleModelCollection(positions, zoom = 14) {
  const models = [];
  const shapes = [
    ['body', [[0,2.2],[0.58,2.08],[0.78,1.62],[0.88,0.95],[0.88,-1.35],[0.72,-1.95],[0,-2.2],[-0.72,-1.95],[-0.88,-1.35],[-0.88,0.95],[-0.78,1.62],[-0.58,2.08]], 0.12, 1.05, '#aeb8c2'],
    ['hood', [[-0.66,1.22],[0.66,1.22],[0.58,1.92],[0,2.08],[-0.58,1.92]], 1.05, 1.22, '#dce2e7'],
    ['trunk', [[-0.62,-1.45],[0.62,-1.45],[0.56,-1.9],[0,-2.08],[-0.56,-1.9]], 1.05, 1.2, '#c5cdd4'],
    ['roof', [[-0.55,0.08],[0.55,0.08],[0.55,-0.52],[-0.55,-0.52]], 1.05, 1.65, '#e1e6ea'],
    ['glass', [[-0.53,0.82],[0.53,0.82],[0.48,0.18],[0,0.08],[-0.48,0.18]], 1.05, 1.2, '#172b3d'],
    ['glass', [[-0.48,-0.62],[0.48,-0.62],[0.52,-1.18],[0,-1.35],[-0.52,-1.18]], 1.05, 1.2, '#172b3d'],
    ['tire', [[-0.94,1.05],[-0.76,1.05],[-0.76,1.62],[-0.94,1.62]], 0.08, 0.62, '#202a34'],
    ['tire', [[0.76,1.05],[0.94,1.05],[0.94,1.62],[0.76,1.62]], 0.08, 0.62, '#202a34'],
    ['tire', [[-0.94,-1.55],[-0.76,-1.55],[-0.76,-0.98],[-0.94,-0.98]], 0.08, 0.62, '#202a34'],
    ['tire', [[0.76,-1.55],[0.94,-1.55],[0.94,-0.98],[0.76,-0.98]], 0.08, 0.62, '#202a34'],
    ['light', [[-0.55,1.91],[-0.26,1.91],[-0.28,2.04],[-0.52,2.04]], 1.05, 1.16, '#fff4d6'],
    ['light', [[0.26,1.91],[0.55,1.91],[0.52,2.04],[0.28,2.04]], 1.05, 1.16, '#fff4d6'],
    ['light', [[-0.55,-1.91],[-0.25,-1.91],[-0.28,-2.03],[-0.52,-2.03]], 1.05, 1.16, '#c83b42'],
    ['light', [[0.25,-1.91],[0.55,-1.91],[0.52,-2.03],[0.28,-2.03]], 1.05, 1.16, '#c83b42'],
  ];
  positions.filter(hasCoordinates).forEach((position) => {
    models.push(vehicleModelFeature(position, 'shadow', shapes[0][1], 0, 0.02, '#0f172a', zoom));
    shapes.forEach(([component, shape, base, height, color], index) => {
      models.push(vehicleModelFeature(position, component === 'body' ? 'body' : `${component}-${index}`, shape, base, height, color, zoom));
    });
    const halo = [[0,2.34],[0.7,2.18],[0.96,1.65],[1.04,0.9],[1.04,-1.45],[0.78,-2.1],[0,-2.36],[-0.78,-2.1],[-1.04,-1.45],[-1.04,0.9],[-0.96,1.65],[-0.7,2.18]];
    const haloColor = ({ moving: '#14B8A6', stopped: '#F59E0B', offline: '#64748B', unknown: '#94A3B8' })[position.status] || '#94A3B8';
    models.push(vehicleModelFeature(position, 'halo', halo, 0.02, 0.03, haloColor, zoom));
  });
  return { type: 'FeatureCollection', features: models };
}

function addMapLayers(map) {
  map.addSource(DEVICE_SOURCE, {
    type: 'geojson',
    data: { type: 'FeatureCollection', features: [] },
    cluster: true,
    clusterRadius: 52,
    clusterMaxZoom: 10,
  });
  map.addSource(DEVICE_MODEL_SOURCE, {
    type: 'geojson',
    data: { type: 'FeatureCollection', features: [] },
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
    id: 'sana-device-vehicle-shadow',
    type: 'fill',
    source: DEVICE_MODEL_SOURCE,
    filter: ['==', ['get', 'component'], 'shadow'],
    paint: {
      'fill-color': '#0f172a',
      'fill-opacity': 0.24,
      'fill-translate': [0, 4],
      'fill-translate-anchor': 'viewport',
      'fill-antialias': true,
    },
    minzoom: 10,
  });
  map.addLayer({
    id: 'sana-device-vehicle-shadow-soft-edge',
    type: 'line',
    source: DEVICE_MODEL_SOURCE,
    filter: ['==', ['get', 'component'], 'shadow'],
    paint: {
      'line-color': '#0f172a',
      'line-width': 4,
      'line-opacity': 0.18,
      'line-blur': 3,
      'line-translate': [0, 4],
      'line-translate-anchor': 'viewport',
    },
    minzoom: 10,
  });
  map.addLayer({
    id: 'sana-device-vehicle-halo',
    type: 'line',
    source: DEVICE_MODEL_SOURCE,
    filter: ['==', ['get', 'component'], 'halo'],
    paint: { 'line-color': ['get', 'color'], 'line-width': 2.5, 'line-opacity': 0.95, 'line-blur': 0.4 },
    minzoom: 10,
  });
  const addVehicleExtrusionLayer = (id, filter, verticalGradient = true) => map.addLayer({
    id,
    type: 'fill-extrusion',
    source: DEVICE_MODEL_SOURCE,
    filter,
    paint: {
      'fill-extrusion-color': ['get', 'color'],
      'fill-extrusion-base': ['get', 'base'],
      'fill-extrusion-height': ['get', 'height'],
      'fill-extrusion-vertical-gradient': verticalGradient,
    },
    minzoom: 10,
  });
  addVehicleExtrusionLayer('sana-device-vehicle-3d-tires',
    ['match', ['get', 'component'], ['tire-6','tire-7','tire-8','tire-9'], true, false]);
  addVehicleExtrusionLayer('sana-device-vehicle-3d-body', ['==', ['get', 'component'], 'body']);
  addVehicleExtrusionLayer('sana-device-vehicle-3d-panels',
    ['match', ['get', 'component'], ['hood-1','trunk-2','roof-3'], true, false]);
  addVehicleExtrusionLayer('sana-device-vehicle-3d-glass', ['match', ['get', 'component'], ['glass-4','glass-5'], true, false], false);
  addVehicleExtrusionLayer('sana-device-vehicle-3d-details',
    ['match', ['get', 'component'], ['light-10','light-11','light-12','light-13'], true, false], false);
  // A nearly transparent footprint keeps the whole raised car clickable,
  // including its roof, glass and wheels, without relying on the old symbol layer.
  map.addLayer({
    id: 'sana-device-vehicle-hit-area',
    type: 'fill',
    source: DEVICE_MODEL_SOURCE,
    filter: ['==', ['get', 'component'], 'body'],
    paint: {
      'fill-color': '#ffffff',
      'fill-opacity': 0.01,
      'fill-antialias': true,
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
  if (position.position_is_matched) {
    const note = document.createElement('div');
    note.style.color = '#0F766E';
    note.textContent = 'موقعیت منطبق‌شده با مسیر جاده';
    root.appendChild(note);
  }
  return root;
}

function animateDeviceSource(map, positions, currentPositionsRef, frameRef, duration, followPosition, followSuspendedRef, latestFollowPositionRef) {
  const source = map.getSource(DEVICE_SOURCE);
  const modelSource = map.getSource(DEVICE_MODEL_SOURCE);
  if (!source || !modelSource) return;

  if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
  const valid = positions.filter(hasCoordinates);
  const previous = currentPositionsRef.current;
  const startedAt = performance.now();
  const targets = new Map(valid.map((position) => [String(position.device_id), position]));
  const starts = new Map();
  targets.forEach((target, id) => {
    const old = previous.get(id);
    starts.set(id, old && hasCoordinates(old) ? old : target);
  });
  const total = Math.max(0, Number(duration) || 0);
  if (!total || !previous.size) {
    currentPositionsRef.current = targets;
    source.setData(toDeviceCollection(valid));
    modelSource.setData(toVehicleModelCollection(valid, map.getZoom()));
    const followed = getFollowedPosition(valid, followPosition);
    if (followed && !followSuspendedRef?.current) {
      if (map.getZoom() < 14) map.setZoom(14);
      map.setCenter([Number(followed.longitude), Number(followed.latitude)]);
    }
    return;
  }

  let lastModelUpdateAt = 0;
  const tick = (now) => {
    const progress = Math.min(1, (now - startedAt) / total);
    const framePositions = valid.map((target) => {
      const start = starts.get(String(target.device_id));
      return {
        ...target,
        latitude: Number(start.latitude) + (Number(target.latitude) - Number(start.latitude)) * progress,
        longitude: Number(start.longitude) + (Number(target.longitude) - Number(start.longitude)) * progress,
      };
    });
    currentPositionsRef.current = new Map(framePositions.map((position) => [String(position.device_id), position]));
    source.setData(toDeviceCollection(framePositions));
    if (now - lastModelUpdateAt >= 100 || progress >= 1) {
      modelSource.setData(toVehicleModelCollection(framePositions, map.getZoom()));
      lastModelUpdateAt = now;
    }
    const followed = getFollowedPosition(framePositions, latestFollowPositionRef?.current ?? followPosition);
    if (followed && !followSuspendedRef?.current) {
      if (map.getZoom() < 14) map.setZoom(14);
      map.setCenter([Number(followed.longitude), Number(followed.latitude)]);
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
  const initialCameraFitRef = useRef(false);
  const popupRef = useRef(null);
  const currentPositionsRef = useRef(new Map());
  const animationFrameRef = useRef(null);
  const onSelectDeviceRef = useRef(onSelectDevice);
  const [loadError, setLoadError] = useState('');
  const [mapReady, setMapReady] = useState(false);
  const [initialCameraFitted, setInitialCameraFitted] = useState(false);
  const mapReadyRef = useRef(false);
  const [hasBuildingExtrusions, setHasBuildingExtrusions] = useState(false);
  const [hasVehicleModel, setHasVehicleModel] = useState(false);
  const [cameraPitch, setCameraPitch] = useState(DEFAULT_PITCH);
  const [tilted, setTilted] = useState(true);
  const [retryToken, setRetryToken] = useState(0);
  const positionsRef = useRef(positions);
  const routeSegmentsRef = useRef(routeSegments);
  const followPositionRef = useRef(followPosition);
  const followSuspendedRef = useRef(false);
  const resumeFollowTimerRef = useRef(null);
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
    setHasVehicleModel(false);
    setCameraPitch(DEFAULT_PITCH);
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
          setHasVehicleModel(true);
          animateDeviceSource(map, positionsRef.current, currentPositionsRef, animationFrameRef, 0, followPositionRef.current, followSuspendedRef, followPositionRef);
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
                zoom: Math.max(map.getZoom(), 14),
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
          map.on('click', 'sana-device-vehicle-hit-area', (event) => {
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
          });
          map.on('click', (event) => {
            const features = map.queryRenderedFeatures(event.point, {
              layers: ['sana-device-cluster-circles', 'sana-device-vehicle-hit-area'],
            });
            if (!features.length) onSelectDeviceRef.current?.(null);
          });
          ['sana-device-cluster-circles', 'sana-device-vehicle-hit-area'].forEach((layer) => {
            map.on('mouseenter', layer, () => { map.getCanvas().style.cursor = 'pointer'; });
            map.on('mouseleave', layer, () => { map.getCanvas().style.cursor = ''; });
          });
          map.on('zoomend', () => {
            const modelSource = map.getSource(DEVICE_MODEL_SOURCE);
            if (modelSource) {
              modelSource.setData(toVehicleModelCollection(
                [...currentPositionsRef.current.values()],
                map.getZoom(),
              ));
            }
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
      popupRef.current?.remove();
      popupRef.current = null;
      map?.remove();
      mapRef.current = null;
      maplibreRef.current = null;
      initialCameraFitRef.current = false;
      currentPositionsRef.current.clear();
    };
  // Map creation is intentionally isolated from live position updates.
  }, [retryToken]);

  useEffect(() => {
    const map = mapRef.current;
    if (!mapReadyRef.current || !map?.getSource(DEVICE_SOURCE)) return;
    animateDeviceSource(map, positions, currentPositionsRef, animationFrameRef, animationDuration, followPositionRef.current, followSuspendedRef, followPositionRef);
  }, [positions, animationDuration]);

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
      zoom: Math.max(map.getZoom(), 14),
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
    <div className="relative h-full min-h-80 w-full overflow-hidden" data-map-ready={mapReady ? "true" : "false"} data-initial-camera-fitted={initialCameraFitted ? "true" : "false"} data-camera-pitch={cameraPitch} data-building-extrusions={hasBuildingExtrusions ? "true" : "false"} data-vehicle-model={hasVehicleModel ? "extruded" : "loading"} data-vehicle-model-count={positions.filter(hasCoordinates).length} data-follow-suspended={followSuspended ? "true" : "false"}>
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

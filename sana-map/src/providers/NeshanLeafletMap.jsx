import { useEffect, useRef, useState } from 'react';
import { NESHAN_LEAFLET_CONFIG } from '../config';
import { animateLeafletMarker, getFollowedPosition, getRouteCoordinatesForPosition } from '../markerAnimation';
import { getDeviceClusters, createClusterIcon } from '../deviceClusters';

const SDK_SCRIPT_ID = 'sana-neshan-leaflet-sdk';
const SDK_STYLE_ID = 'sana-neshan-leaflet-style';
const SDK_BASE = 'https://static.neshan.org/sdk/leaflet/v1.9.4/neshan-sdk/v1.0.8';
const SDK_LOADED_FLAG = '__SANA_NESHAN_LEAFLET_SDK_LOADED__';

const SDK_STYLE_LOADED_FLAG = '__SANA_NESHAN_LEAFLET_STYLE_LOADED__';
const SDK_SCRIPT_LOADED_FLAG = '__SANA_NESHAN_LEAFLET_SCRIPT_LOADED__';
let sdkLoadPromise = null;

function loadNeshanSdk() {
  if (
    window[SDK_LOADED_FLAG]
    && window[SDK_STYLE_LOADED_FLAG]
    && window.L?.Map
  ) {
    return Promise.resolve(window.L);
  }
  if (sdkLoadPromise) return sdkLoadPromise;

  let link = null;
  let script = null;
  const stylePromise = window[SDK_STYLE_LOADED_FLAG]
    ? Promise.resolve()
    : new Promise((resolve, reject) => {
      const staleStyle = document.getElementById(SDK_STYLE_ID);
      if (staleStyle) staleStyle.remove();

      link = document.createElement('link');
      link.id = SDK_STYLE_ID;
      link.rel = 'stylesheet';
      link.href = `${SDK_BASE}/index.css`;
      link.onload = () => {
        window[SDK_STYLE_LOADED_FLAG] = true;
        resolve();
      };
      link.onerror = () => reject(new Error('بارگذاری سبک نقشه نشان ناموفق بود.'));
      document.head.appendChild(link);
    });

  const scriptPromise = window[SDK_SCRIPT_LOADED_FLAG] && window.L?.Map
    ? Promise.resolve(window.L)
    : new Promise((resolve, reject) => {
      // A script that previously fired "error" must not be reused: its load/error
      // event has already happened, so listeners attached later would wait forever.
      const staleScript = document.getElementById(SDK_SCRIPT_ID);
      if (staleScript) staleScript.remove();

      script = document.createElement('script');
      script.id = SDK_SCRIPT_ID;
      script.src = `${SDK_BASE}/index.js`;
      script.async = true;
      script.onload = () => {
        if (window.L?.Map) {
          window[SDK_SCRIPT_LOADED_FLAG] = true;
          resolve(window.L);
        } else {
          reject(new Error('SDK نشان بارگذاری شد اما Leaflet در دسترس نیست.'));
        }
      };
      script.onerror = () => reject(new Error('بارگذاری SDK نقشه نشان ناموفق بود.'));
      document.head.appendChild(script);
    });

  sdkLoadPromise = Promise.all([stylePromise, scriptPromise])
    .then(([, L]) => {
      window[SDK_LOADED_FLAG] = true;
      window[SDK_STYLE_LOADED_FLAG] = true;
      return L;
    })
    .catch((error) => {
      if (!window[SDK_SCRIPT_LOADED_FLAG]) script?.remove();
      link?.remove();
      window[SDK_LOADED_FLAG] = false;
      window[SDK_STYLE_LOADED_FLAG] = false;
      sdkLoadPromise = null;
      throw error;
    });

  return sdkLoadPromise;
}

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[char]);
}

function formatLastSeen(value) {
  if (!value) return 'نامشخص';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return 'نامشخص';
  return new Intl.DateTimeFormat('fa-IR', {
    timeZone: 'Asia/Tehran',
    dateStyle: 'short',
    timeStyle: 'medium',
  }).format(date);
}

function formatSpeed(value) {
  const speed = Number(value);
  return value == null || !Number.isFinite(speed) ? '—' : speed.toFixed(1);
}

function markerColor(position) {
  if (position.status === 'offline') return '#64748B';
  if (position.status === 'unknown') return '#94A3B8';
  if (position.status === 'moving') return '#14B8A6';
  return '#F59E0B';
}

function headingDegrees(position) {
  const value = Number(position.heading);
  return Number.isFinite(value) && value >= 0 && value <= 360 ? value % 360 : 0;
}

function createDeviceIcon(L, position) {
  const color = markerColor(position);
  const angle = headingDegrees(position);
  return L.divIcon({
    className: 'sana-map-device-icon',
    iconSize: [32, 38],
    iconAnchor: [16, 19],
    popupAnchor: [0, -20],
    html: `<div style="width:36px;height:42px;display:flex;align-items:center;justify-content:center;filter:drop-shadow(0 2px 3px #0006)"><svg width="32" height="40" viewBox="0 0 32 40" aria-hidden="true"><path d="M16 2 L29 35 L16 28 L3 35 Z" fill="${color}" stroke="#ffffff" stroke-width="2" stroke-linejoin="round" transform="rotate(${angle} 16 20)"/></svg></div>`,
  });
}

const ATTRIBUTE_LABELS = {
  priority: 'اولویت پیام', sat: 'تعداد ماهواره', event: 'کد رویداد', ignition: 'سوئیچ', motion: 'حرکت',
  rssi: 'قدرت سیگنال GSM', gpsStatus: 'وضعیت GPS', pdop: 'PDOP', hdop: 'HDOP',
  power: 'ولتاژ خارجی', battery: 'ولتاژ باتری', fuel: 'سوخت', fuelLevel: 'سطح سوخت',
  odometer: 'کیلومترشمار', totalDistance: 'مسافت کل', distance: 'مسافت پیام',
  hours: 'ساعت موتور', adc1: 'ورودی آنالوگ ۱', adc2: 'ورودی آنالوگ ۲',
  operator: 'شناسه اپراتور', ip: 'IP دستگاه', alarm: 'هشدار', charge: 'شارژ',
  door: 'وضعیت درب', temp1: 'دمای ۱', temp2: 'دمای ۲', deviceTemp: 'دمای دستگاه',
};
const COMMON_ATTRIBUTES = ['ignition','motion','sat','rssi','power','battery','fuel','odometer','hours','event','priority','gpsStatus','hdop','pdop'];
function attributeRows(attributes = {}) {
  const values = attributes && typeof attributes === 'object' && !Array.isArray(attributes) ? attributes : {};
  const keys = [...new Set([...COMMON_ATTRIBUTES, ...Object.keys(values)])];
  return keys.map((key) => {
    const value = Object.prototype.hasOwnProperty.call(values, key) ? values[key] : undefined;
    const display = value === undefined || value === null || value === '' ? 'فاقد اطلاعات' : typeof value === 'boolean' ? (value ? 'بله / فعال' : 'خیر / غیرفعال') : typeof value === 'object' ? JSON.stringify(value) : String(value);
    return '<div style="display:flex;justify-content:space-between;gap:12px;border-bottom:1px solid #ddd;padding:2px 0"><span>' + escapeHtml(ATTRIBUTE_LABELS[key] || key) + ' <small style="color:#777">(' + escapeHtml(key) + ')</small></span><strong data-latin-digits="true" style="overflow-wrap:anywhere">' + escapeHtml(display) + '</strong></div>';
  }).join('');
}

function popupHtml(position) {
  const title = position.vehicle_plate || position.imei || `دستگاه ${position.device_id}`;
  const status = position.status === 'moving' ? 'در حرکت' : position.status === 'offline' ? 'آفلاین' : position.status === 'stopped' ? 'متوقف' : 'نامشخص';
  const connection = position.connection_status === 'online' ? 'متصل' : position.connection_status === 'offline' ? 'قطع' : 'نامشخص';
  const positionNote = position.gps_fix_status === 'stale'
    ? '<div style="color:#F59E0B;margin-top:6px">زمان ثبت GPS قدیمی است؛ این مختصات موقعیت زنده تازه نیست.</div>'
    : position.gps_fix_status === 'invalid'
      ? '<div style="color:#F59E0B;margin-top:6px">Fix فعلی نامعتبر است؛ آخرین مختصات معتبر نمایش داده می‌شود.</div>'
      : '';
  const matchingNote = position.position_is_matched
    ? '<div style="color:#0F766E;margin-top:6px">تطبیق نقشه‌ای: انجام شده</div>'
    : '<div style="color:#64748B;margin-top:6px">تطبیق نقشه‌ای: انجام نشده؛ حرکت بر اساس GPS خام</div>';
  const gpsUpdateNote = position.gps_update_status === 'waiting' || position.gps_update_status === 'missing'
    ? '<div style="color:#64748B;margin-top:6px">موقعیت جدیدی دریافت نشده؛ مارکر در آخرین موقعیت ثابت مانده است.</div>'
    : position.gps_update_status === 'invalid'
      ? '<div style="color:#B45309;margin-top:6px">آخرین Fix معتبر نیست؛ مارکر از آخرین موقعیت معتبر جلوتر نمی‌رود.</div>'
      : position.playout_pending
        ? '<div style="color:#B45309;margin-top:6px">موقعیت در حال آماده‌سازی برای نمایش با تأخیر کنترل‌شده است.</div>'
        : '';
  return `<div dir="rtl" style="font-family:Tahoma,sans-serif;min-width:190px;color:#111">
    <div data-latin-digits="true" style="font-weight:700;margin-bottom:8px">${escapeHtml(title)}</div>
    <div data-latin-digits="true">شناسه دستگاه: ${escapeHtml(position.imei)}</div>
    <div>اتصال: ${connection}</div>
    <div>وضعیت حرکت: ${status}</div>
    <div>${position.position_is_current ? 'سرعت' : 'آخرین سرعت ثبت‌شده'}: ${escapeHtml(formatSpeed(position.speed))} km/h</div>
    <div>زمان پیام دستگاه: ${escapeHtml(formatLastSeen(position.device_time))}</div>
    <div>زمان دریافت Traccar: ${escapeHtml(formatLastSeen(position.last_seen))}</div>
    <div style="font-weight:700;margin-top:8px">Attributeهای Traccar</div>
    <div style="max-height:240px;overflow-y:auto;margin-top:4px">${attributeRows(position.attributes)}</div>
    ${positionNote}
    ${gpsUpdateNote}
    ${matchingNote}
  </div>`;
}

export default function NeshanLeafletMap({ positions, onSelectDevice, followPosition = false, animationDuration = 10000, routeSegments = [], showRouteGeometry = true }) {
  const elementRef = useRef(null);
  const mapRef = useRef(null);
  const markersRef = useRef(new Map());
  const clusterMarkersRef = useRef(new Map());
  const routeLayersRef = useRef([]);
  const positionsRef = useRef(positions);
  const hasFitBoundsRef = useRef(false);
  const lastFollowKeyRef = useRef(null);
  const [loadError, setLoadError] = useState('');
  const [mapReady, setMapReady] = useState(false);
  const [sdkAttempt, setSdkAttempt] = useState(0);

  useEffect(() => {
    positionsRef.current = positions;
  }, [positions]);

  useEffect(() => {
    const L = window.L;
    const map = mapRef.current;
    if (!L || !map) return;
    routeLayersRef.current.forEach((layer) => layer.remove());
    routeLayersRef.current = [];
    const points = routeSegments.flatMap((segment) => segment.coordinates || []);
    if (showRouteGeometry) {
      routeSegments.forEach((segment) => {
        if (!segment.coordinates || segment.coordinates.length < 2) return;
        const line = L.polyline(segment.coordinates, { color: segment.color, weight: 5, opacity: 0.95, lineCap: 'round', lineJoin: 'round' }).addTo(map);
        routeLayersRef.current.push(line);
      });
    }
    if (!followPosition && points.length >= 2) map.fitBounds(L.latLngBounds(points), { padding: [36, 36], maxZoom: 15 });
    return () => {
      routeLayersRef.current.forEach((layer) => layer.remove());
      routeLayersRef.current = [];
    };
  }, [routeSegments, loadError, mapReady, followPosition, showRouteGeometry]);

  useEffect(() => {
    let cancelled = false;

    if (!NESHAN_LEAFLET_CONFIG.apiKey) {
      setLoadError('کلید نقشه نشان تنظیم نشده است. مقدار VITE_NESHAN_API_KEY را در sana-panel/.env قرار دهید و پنل را دوباره اجرا کنید.');
      return undefined;
    }

    loadNeshanSdk()
      .then((L) => {
        if (cancelled || !elementRef.current) return;
        const map = new L.Map(elementRef.current, {
          key: NESHAN_LEAFLET_CONFIG.apiKey,
          maptype: NESHAN_LEAFLET_CONFIG.mapType,
          center: NESHAN_LEAFLET_CONFIG.center,
          zoom: NESHAN_LEAFLET_CONFIG.zoom,
          zoomControl: false,
        });
        L.control.zoom({ position: 'topleft' }).addTo(map);
        mapRef.current = map;
        map.on('click', () => onSelectDevice?.(null));
        setMapReady(true);
        setLoadError('');
        syncMarkers(L, map, positionsRef.current, markersRef, clusterMarkersRef, onSelectDevice, animationDuration, followPosition, routeSegments);
        const followed = getFollowedPosition(positionsRef.current, followPosition);
        if (followed) {
          map.setView([Number(followed.latitude), Number(followed.longitude)], Math.max(map.getZoom(), 14), { animate: false });
          lastFollowKeyRef.current = String(followed.device_id);
          hasFitBoundsRef.current = true;
        } else if (!hasFitBoundsRef.current && positionsRef.current.some(hasValidCoordinates)) {
          const bounds = L.latLngBounds(positionsRef.current.filter(hasValidCoordinates).map((item) => [Number(item.latitude), Number(item.longitude)]));
          map.fitBounds(bounds, { padding: [36, 36], maxZoom: 14 });
          hasFitBoundsRef.current = true;
        }
      })
      .catch((error) => {
        if (!cancelled) setLoadError(error.message || 'نقشه بارگذاری نشد.');
      });

    return () => {
      cancelled = true;
      if (mapRef.current) {
        mapRef.current.remove();
        mapRef.current = null;
      }
      clusterMarkersRef.current.forEach((marker) => marker.remove());
      clusterMarkersRef.current.clear();
      routeLayersRef.current.forEach((layer) => layer.remove());
      routeLayersRef.current = [];
      markersRef.current.clear();
      hasFitBoundsRef.current = false;
      lastFollowKeyRef.current = null;
    };
  }, [onSelectDevice, sdkAttempt]);

  useEffect(() => {
    const map = mapRef.current;
    const L = window.L;
    if (!map || !L) return;
    syncMarkers(L, map, positions, markersRef, clusterMarkersRef, onSelectDevice, animationDuration, followPosition, routeSegments);

    const refreshMarkers = () => {
      syncMarkers(
        L,
        map,
        positionsRef.current,
        markersRef,
        clusterMarkersRef,
        onSelectDevice,
        animationDuration,
        followPosition,
        routeSegments,
      );
    };
    map.on('zoomend', refreshMarkers);

    const followed = getFollowedPosition(positions, followPosition);
    if (followed) {
      const key = String(followed.device_id);
      if (lastFollowKeyRef.current !== key) {
        map.setView(
          [Number(followed.latitude), Number(followed.longitude)],
          Math.max(map.getZoom(), 14),
          { animate: false },
        );
        lastFollowKeyRef.current = key;
        hasFitBoundsRef.current = true;
      }
    } else {
      lastFollowKeyRef.current = null;
      if (!hasFitBoundsRef.current && positions.some(hasValidCoordinates)) {
        const bounds = L.latLngBounds(positions.filter(hasValidCoordinates).map((item) => [Number(item.latitude), Number(item.longitude)]));
        map.fitBounds(bounds, { padding: [36, 36], maxZoom: 14 });
        hasFitBoundsRef.current = true;
      }
    }

    return () => {
      map.off('zoomend', refreshMarkers);
    };
  }, [positions, onSelectDevice, followPosition, animationDuration, routeSegments]);

  return (
    <div className="relative h-full min-h-80 w-full">
      <style>{`@keyframes sana-map-pulse { 0%,100% { transform: scale(1); } 50% { transform: scale(1.08); } }`}</style>
      <div ref={elementRef} className="absolute inset-0 h-full w-full" />
      {loadError && (
        <div className="absolute inset-0 z-[1000] flex items-center justify-center bg-bg-elevated/95 p-6 text-center">
          <div className="max-w-lg">
            <div className="mb-2 text-sm font-semibold text-text-primary">نقشه در دسترس نیست</div>
            <p className="text-sm text-text-secondary">{loadError}</p>
            <button
              type="button"
              onClick={() => {
                setLoadError('');
                setSdkAttempt((attempt) => attempt + 1);
              }}
              className="mt-4 rounded-lg border border-border-base bg-bg-base px-4 py-2 text-xs font-medium text-text-primary transition hover:bg-bg-elevated"
            >
              تلاش مجدد برای بارگذاری نقشه
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function hasValidCoordinates(position) {
  return position?.has_position === true
    && position.latitude !== null && position.latitude !== undefined && position.latitude !== ''
    && position.longitude !== null && position.longitude !== undefined && position.longitude !== ''
    && Number.isFinite(Number(position.latitude)) && Number.isFinite(Number(position.longitude))
    && Number(position.latitude) >= -90 && Number(position.latitude) <= 90
    && Number(position.longitude) >= -180 && Number(position.longitude) <= 180;
}

function syncMarkers(
  L,
  map,
  positions,
  markersRef,
  clusterMarkersRef,
  onSelectDevice,
  animationDuration = 10000,
  followPosition = false,
  routeSegments = [],
) {
  const validPositions = positions.filter(hasValidCoordinates);
  const visibleIds = new Set(validPositions.map((item) => String(item.device_id)));
  const clusters = getDeviceClusters(map, validPositions, followPosition);
  const individualIds = new Set(
    clusters
      .filter((item) => item.type === 'device')
      .map((item) => String(item.position.device_id))
  );
  const clusterIds = new Set(
    clusters.filter((item) => item.type === 'cluster').map((item) => item.id)
  );

  for (const [id, marker] of markersRef.current.entries()) {
    if (!visibleIds.has(id)) {
      marker.remove();
      markersRef.current.delete(id);
    }
  }

  for (const [id, marker] of clusterMarkersRef.current.entries()) {
    if (!clusterIds.has(id)) {
      marker.remove();
      clusterMarkersRef.current.delete(id);
    }
  }

  const followed = getFollowedPosition(validPositions, followPosition);

  validPositions.forEach((position) => {
    const id = String(position.device_id);
    const target = [Number(position.latitude), Number(position.longitude)];
    const shouldShow = individualIds.has(id);
    let marker = markersRef.current.get(id);

    if (!marker && !shouldShow) return;

    const keepCentered = Boolean(followed && String(followed.device_id) === id);
    const routeCoordinates = getRouteCoordinatesForPosition(routeSegments, position);

    if (!marker) {
      marker = L.marker(target, {
        icon: createDeviceIcon(L, position),
      }).addTo(map);
      marker.on('click', () => onSelectDevice?.(position.device_id));
      markersRef.current.set(id, marker);

      if (keepCentered) {
        animateLeafletMarker(marker, target, 0, {
          map,
          keepCentered: true,
        });
      }
    } else if (!shouldShow) {
      marker.setLatLng(target);
      if (map.hasLayer(marker)) marker.remove();
      marker.setIcon(createDeviceIcon(L, position));
    } else {
      if (!map.hasLayer(marker)) marker.addTo(map);

      animateLeafletMarker(
        marker,
        target,
        Number(position.animation_duration_ms) || animationDuration,
        { map, keepCentered, routeCoordinates },
      );
      marker.setIcon(createDeviceIcon(L, position));
    }
  });

  clusters.forEach((cluster) => {
    if (cluster.type !== 'cluster') return;

    const content = `
      <div dir="rtl" style="min-width:150px;padding:5px 8px;font-family:Tahoma,sans-serif;font-size:12px;line-height:2;color:#1f2937">
        <strong>${cluster.total} دستگاه در این محدوده</strong>
        <div><span style="color:#14B8A6">●</span> در حرکت: ${cluster.counts.moving}</div>
        <div><span style="color:#F59E0B">●</span> متوقف: ${cluster.counts.stopped}</div>
        <div><span style="color:#64748B">●</span> آفلاین: ${cluster.counts.offline}</div>
        <div><span style="color:#94A3B8">●</span> نامشخص: ${cluster.counts.unknown}</div>
      </div>`;

    let marker = clusterMarkersRef.current.get(cluster.id);

    if (!marker) {
      marker = L.marker(
        [cluster.latitude, cluster.longitude],
        {
          icon: createClusterIcon(L, cluster),
          bubblingMouseEvents: false,
        },
      ).addTo(map);

      marker.bindPopup(content, {
        closeButton: false,
        closeOnClick: true,
        autoClose: true,
        autoPan: false,
        className: 'sana-cluster-popup',
      });

      marker.on('mouseover', () => marker.openPopup());
      marker.on('mouseout', () => marker.closePopup());
      marker.on('click', (event) => {
        event.originalEvent?.stopPropagation();
        marker.openPopup();
      });

      clusterMarkersRef.current.set(cluster.id, marker);
    } else {
      marker.setLatLng([cluster.latitude, cluster.longitude]);
      marker.setIcon(createClusterIcon(L, cluster));
      marker.setPopupContent(content);
    }
  });
}

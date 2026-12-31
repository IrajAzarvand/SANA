import { useEffect, useRef } from 'react';
import { Marker, MapContainer, TileLayer, useMap, Polyline } from 'react-leaflet';
import L from 'leaflet';
import { animateLeafletMarker, getFollowedPosition, getRouteCoordinatesForPosition } from '../markerAnimation';
import DeviceMarkersLayer from './DeviceMarkersLayer';
import 'leaflet/dist/leaflet.css';


const DEFAULT_CENTER = [32.4279, 53.688];
const DEFAULT_ZOOM = 5;

function OpenFreeMapLayer() {
  const map = useMap();

  useEffect(() => {
    let disposed = false;
    let layer;

    import('./OpenFreeMapLayer')
      .then(({ addOpenFreeMapLayer }) => {
        if (!disposed) {
          layer = addOpenFreeMapLayer(map);
        }
      })
      .catch((error) => {
        console.error('Failed to load the OpenFreeMap layer.', error);
      });

    return () => {
      disposed = true;
      layer?.remove();
    };
  }, [map]);

  return null;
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

function createDeviceIcon(position) {
  const color = markerColor(position);
  const angle = headingDegrees(position);
  const markerId = `sana-device-${String(position.device_id ?? 'marker').replace(/[^a-zA-Z0-9_-]/g, '-')}`;
  return L.divIcon({
    className: 'sana-map-device-icon',
    iconSize: [36, 42],
    iconAnchor: [18, 21],
    popupAnchor: [0, -20],
    html: `
      <div style="width:36px;height:42px;display:flex;align-items:center;justify-content:center;filter:drop-shadow(0 3px 3px #0f172a80) drop-shadow(0 0 1px #ffffff)">
        <svg width="32" height="40" viewBox="0 0 32 40" aria-hidden="true" focusable="false">
          <defs>
            <linearGradient id="${markerId}-body" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#ffffff" stop-opacity="0.58"/>
              <stop offset="20%" stop-color="${color}"/>
              <stop offset="72%" stop-color="${color}"/>
              <stop offset="100%" stop-color="#102033" stop-opacity="0.72"/>
            </linearGradient>
            <linearGradient id="${markerId}-gloss" x1="0%" y1="0%" x2="100%" y2="0%">
              <stop offset="0%" stop-color="#ffffff" stop-opacity="0.52"/>
              <stop offset="100%" stop-color="#ffffff" stop-opacity="0.02"/>
            </linearGradient>
          </defs>
          <g transform="rotate(${angle} 16 20)">
            <path d="M16 2 L29 35 L16 28 L3 35 Z" transform="translate(0 2.2)" fill="#0f172a" opacity="0.48"/>
            <path d="M16 2 L29 35 L16 28 L3 35 Z" fill="url(#${markerId}-body)" stroke="#ffffff" stroke-width="3.4" stroke-linejoin="round"/>
            <path d="M16 5.5 L6.2 32.2 L16 26.3 Z" fill="url(#${markerId}-gloss)" opacity="0.82"/>
            <path d="M16 5.5 L24.8 29.8" fill="none" stroke="#ffffff" stroke-opacity="0.34" stroke-width="1.1" stroke-linecap="round"/>
          </g>
        </svg>
      </div>`,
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
function formatAttributeValue(value) {
  if (value === null || value === undefined || value === '') return 'مقدار ارسال نشده';
  if (typeof value === 'boolean') return value ? 'بله / فعال' : 'خیر / غیرفعال';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}
function attributeRows(attributes = {}) {
  const values = attributes && typeof attributes === 'object' && !Array.isArray(attributes) ? attributes : {};
  const keys = [...new Set([...COMMON_ATTRIBUTES, ...Object.keys(values)])];
  return keys.map((key) => ({ key, label: ATTRIBUTE_LABELS[key] || key, value: Object.prototype.hasOwnProperty.call(values, key) ? formatAttributeValue(values[key]) : 'فاقد اطلاعات' }));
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

function ClearFollowOnMapClick({ onSelectDevice }) {
  const map = useMap();

  useEffect(() => {
    const clearFollow = () => onSelectDevice?.(null);

    map.on('click', clearFollow);
    return () => map.off('click', clearFollow);
  }, [map, onSelectDevice]);

  return null;
}

function FitInitialBounds({ positions, followPosition = false, routeSegments = [] }) {
  const map = useMap();
  const fitted = useRef(false);
  const lastFollowKey = useRef(null);

  useEffect(() => {
    const followed = getFollowedPosition(positions, followPosition);
    if (followed) {
      const key = String(followed.device_id);
      if (lastFollowKey.current !== key) {
        map.setView(
          [Number(followed.latitude), Number(followed.longitude)],
          Math.max(map.getZoom(), 14),
          { animate: false },
        );
        lastFollowKey.current = key;
        fitted.current = true;
      }
      return;
    }

    lastFollowKey.current = null;
    if (!positions.length || fitted.current) return;
    const routePoints = followPosition ? [] : routeSegments.flatMap((segment) => segment.coordinates || []);
    const points = routePoints.length ? routePoints : positions
      .filter((item) => Number.isFinite(Number(item.latitude)) && Number.isFinite(Number(item.longitude)))
      .map((item) => [Number(item.latitude), Number(item.longitude)]);
    if (!points.length) return;
    if (points.length === 1) {
      map.setView(points[0], 14);
    } else {
      map.fitBounds(points, { padding: [36, 36], maxZoom: 14 });
    }
    fitted.current = true;
  }, [map, positions, followPosition, routeSegments]);

  return null;
}

export default function OpenStreetMapLeafletMap({ positions = [], onSelectDevice, followPosition = false, animationDuration = 10000, routeSegments = [], baseLayer = 'osm' }) {
  const validPositions = positions.filter((item) => (
    item.has_position === true
    && item.latitude !== null && item.latitude !== undefined && item.latitude !== ''
    && item.longitude !== null && item.longitude !== undefined && item.longitude !== ''
    && Number.isFinite(Number(item.latitude))
    && Number.isFinite(Number(item.longitude))
    && Number(item.latitude) >= -90
    && Number(item.latitude) <= 90
    && Number(item.longitude) >= -180
    && Number(item.longitude) <= 180
  ));
  const followed = getFollowedPosition(validPositions, followPosition);

  const renderDeviceMarker = (position) => {
    const routeCoordinates = getRouteCoordinatesForPosition(routeSegments, position);
    return (
      <AnimatedDeviceMarker
        key={String(position.device_id)}
        position={position}
        icon={createDeviceIcon(position)}
        onSelectDevice={onSelectDevice}
        animationDuration={Number(position.animation_duration_ms) || animationDuration}
        keepCentered={Boolean(followed && String(followed.device_id) === String(position.device_id))}
        routeCoordinates={routeCoordinates}
      />
    );
  };

  return (
    <div className="relative h-full min-h-80 w-full">
      <MapContainer
        center={DEFAULT_CENTER}
        zoom={DEFAULT_ZOOM}
        scrollWheelZoom
        zoomControl
        style={{ height: '100%', width: '100%' }}
      >
        {baseLayer === 'openfreemap' ? (
          <OpenFreeMapLayer />
        ) : (
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
            maxZoom={19}
          />
        )}
        <ClearFollowOnMapClick onSelectDevice={onSelectDevice} />
        <FitInitialBounds positions={validPositions} followPosition={followPosition} routeSegments={routeSegments} />
        {routeSegments.map((segment, index) => segment.coordinates?.length >= 2 && (
          <Polyline key={`${segment.speedBand}-${index}`} positions={segment.coordinates} pathOptions={{ color: segment.color, weight: 5, opacity: 0.95, lineCap: 'round', lineJoin: 'round' }} />
        ))}
        <DeviceMarkersLayer
          positions={validPositions}
          followPosition={followPosition}
          renderDeviceMarker={renderDeviceMarker}
        />
      </MapContainer>
    </div>
  );
}


function AnimatedDeviceMarker({ position, icon, onSelectDevice, animationDuration, keepCentered = false, routeCoordinates, children }) {
  const map = useMap();
  const markerRef = useRef(null);
  const initialPositionRef = useRef([Number(position.latitude), Number(position.longitude)]);

  useEffect(() => {
    const marker = markerRef.current;
    if (!marker) return;
    animateLeafletMarker(marker, [Number(position.latitude), Number(position.longitude)], animationDuration, {
      map,
      keepCentered,
      routeCoordinates,
    });
  }, [map, position.latitude, position.longitude, animationDuration, keepCentered, routeCoordinates]);

  return (
    <Marker
      ref={markerRef}
      position={initialPositionRef.current}
      icon={icon}
      eventHandlers={{ click: () => onSelectDevice?.(position.device_id) }}
    >
      {children}
    </Marker>
  );
}

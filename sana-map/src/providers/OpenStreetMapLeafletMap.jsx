import { useEffect, useRef } from 'react';
import { Marker, MapContainer, TileLayer, useMap, Polyline } from 'react-leaflet';
import L from 'leaflet';
import { animateLeafletMarker, getFollowedPosition } from '../markerAnimation';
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
  return L.divIcon({
    className: 'sana-map-device-icon',
    iconSize: [32, 38],
    iconAnchor: [16, 19],
    popupAnchor: [0, -18],
    html: `<div style="width:32px;height:38px;display:flex;align-items:center;justify-content:center;filter:drop-shadow(0 2px 3px #0006)"><svg width="28" height="36" viewBox="0 0 32 40" aria-hidden="true"><path d="M16 2 L29 35 L16 28 L3 35 Z" fill="${color}" stroke="#ffffff" stroke-width="2" stroke-linejoin="round" transform="rotate(${angle} 16 20)"/></svg></div>`,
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
    const routeCoordinates = routeSegments.find(
      (segment) => String(segment.device_id) === String(position.device_id),
    )?.coordinates;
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

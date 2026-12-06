export const TRACCAR_ATTRIBUTE_LABELS = {
  ignition: 'سوئیچ',
  motion: 'حرکت',
  satellites: 'ماهواره‌ها',
  sat: 'ماهواره‌ها',
  rssi: 'سیگنال',
  gsm: 'سیگنال',
  battery: 'باتری',
  batteryVoltage: 'ولتاژ باتری',
  power: 'ولتاژ',
  voltage: 'ولتاژ',
  odometer: 'کیلومترشمار',
  totalDistance: 'مسافت کل',
  hours: 'کارکرد',
  engineHours: 'کارکرد',
  fuel: 'سوخت',
  fuelLevel: 'سطح سوخت',
  alarm: 'هشدار',
  status: 'وضعیت',
  event: 'رویداد',
  hdop: 'دقت افقی',
  priority: 'اولویت',
  io200: 'خواب',
  io69: 'ماهواره',
  pdop: 'دقت',
  io68: 'جریان',
  operator: 'اپراتور',
  gpsStatus: 'وضعیت GPS',
  distance: 'مسافت پیام',
  adc1: 'ورودی آنالوگ ۱',
  adc2: 'ورودی آنالوگ ۲',
  ip: 'IP دستگاه',
  charge: 'شارژ',
  door: 'وضعیت درب',
  temp1: 'دمای ۱',
  temp2: 'دمای ۲',
  deviceTemp: 'دمای دستگاه',
};


const TRACCAR_EVENT_METADATA_LABELS = {
  id: 'شناسه رویداد Traccar',
  deviceId: 'شناسه دستگاه در Traccar',
  positionId: 'شناسه موقعیت در Traccar',
  geofenceId: 'شناسه محدوده جغرافیایی',
  maintenanceId: 'شناسه سرویس Traccar',
};

function formatTraccarAttributeValue(value) {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'boolean') return value ? 'بله' : 'خیر';
  if (typeof value === 'string') return value.length ? value : '—';
  if (typeof value === 'number') return String(value);
  try {
    const serialized = JSON.stringify(value, null, 2);
    return serialized === undefined ? String(value) : serialized;
  } catch {
    return String(value);
  }
}

export function buildTraccarEventDetails(event = {}) {
  const metadata = [
    ['id', event.id],
    ['deviceId', event.traccar_device_id],
    ['positionId', event.position_id],
    ['geofenceId', event.geofence_id],
    ['maintenanceId', event.maintenance_id],
  ];
  const rows = metadata
    .filter(([, value]) => value !== null && value !== undefined && value !== '')
    .map(([key, value]) => ({
      id: `metadata:${key}`,
      key,
      label: TRACCAR_EVENT_METADATA_LABELS[key],
      value: formatTraccarAttributeValue(value),
    }));
  const attributes = event.attributes && typeof event.attributes === 'object' && !Array.isArray(event.attributes)
    ? event.attributes
    : {};
  for (const [key, value] of Object.entries(attributes)) {
    rows.push({
      id: `attribute:${key}`,
      key,
      label: TRACCAR_ATTRIBUTE_LABELS[key] || key,
      value: formatTraccarAttributeValue(value),
    });
  }
  return rows;
}

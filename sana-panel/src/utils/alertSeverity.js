// Severity groups are based on Traccar's documented alarm vocabulary.
const CRITICAL_ALARMS = new Set([
  'sos', 'accident', 'falldown', 'fuelleak', 'tampering', 'removing', 'fatiguedriving',
]);

const WARNING_ALARMS = new Set([
  'general', 'vibration', 'movement', 'overspeed', 'lowspeed', 'lowpower', 'lowbattery',
  'fault', 'door', 'geofence', 'geofenceenter', 'geofenceexit', 'gpsantennacut', 'tow',
  'idle', 'highrpm', 'hardacceleration', 'hardbraking', 'hardcornering', 'lanechange',
  'poweroff', 'powercut', 'temperature', 'parking', 'bonnet', 'footbrake', 'jamming',
]);

const INFO_ALARMS = new Set(['poweron', 'powerrestored', 'lock', 'unlock']);

function normalizeAlarmCode(value) {
  return String(value || '').trim().replaceAll(' ', '').replaceAll('_', '').replaceAll('-', '').toLowerCase();
}

function alarmSeverity(value) {
  const code = normalizeAlarmCode(value);
  if (CRITICAL_ALARMS.has(code)) return 'critical';
  if (WARNING_ALARMS.has(code)) return 'warning';
  if (INFO_ALARMS.has(code)) return 'info';
  return 'warning';
}

const SEVERITY_RANK = { info: 0, warning: 1, critical: 2 };

export function resolveGpsAlertSeverity(alert, fallbackSeverity = 'info') {
  if (alert?.type !== 'alarm') return fallbackSeverity;

  const rawAlarm = alert?.attributes?.alarm;
  const alarms = Array.isArray(rawAlarm)
    ? rawAlarm
    : typeof rawAlarm === 'string'
      ? rawAlarm.split(',')
      : [];
  if (!alarms.length) return 'warning';

  return alarms
    .map(alarmSeverity)
    .reduce((highest, current) => (
      SEVERITY_RANK[current] > SEVERITY_RANK[highest] ? current : highest
    ), 'info');
}

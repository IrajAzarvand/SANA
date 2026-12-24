function parseFixTimestamp(value) {
  if (typeof value !== 'string' || !value.trim()) return null;
  const timestamp = Date.parse(value);
  return Number.isFinite(timestamp) ? timestamp : null;
}

const POSITION_FIELDS = [
  'latitude',
  'longitude',
  'has_position',
  'position_is_current',
  'position_is_matched',
  'match_provider',
  'matched_at',
  'speed',
  'heading',
  'device_time',
  'attributes',
  'gps_fix_status',
  'fix_age_seconds',
];

function retainPositionFields(incoming, previous) {
  const retained = { ...incoming };
  POSITION_FIELDS.forEach((field) => {
    if (Object.prototype.hasOwnProperty.call(previous, field)) {
      retained[field] = previous[field];
    }
  });
  return retained;
}

/**
 * Merge live-map refreshes without allowing an older GPS fix to move a marker
 * backwards. Connection metadata still comes from the newest API response.
 */
export function mergeLiveMapPositions(previousPositions, incomingPositions) {
  const previousByDevice = new Map(
    (Array.isArray(previousPositions) ? previousPositions : [])
      .map((item) => [String(item.device_id), item]),
  );

  return (Array.isArray(incomingPositions) ? incomingPositions : []).map((incoming) => {
    const previous = previousByDevice.get(String(incoming.device_id));
    if (!previous) return incoming;

    const previousFixTime = parseFixTimestamp(previous.device_time);
    const incomingFixTime = parseFixTimestamp(incoming.device_time);

    if (
      previousFixTime !== null
      && (incomingFixTime === null || incomingFixTime < previousFixTime)
    ) {
      return retainPositionFields(incoming, previous);
    }

    // An invalid newer fix must not erase the last usable marker coordinate.
    if (incoming.has_position !== true && previous.has_position === true) {
      const retained = retainPositionFields(incoming, previous);
      retained.device_time = incoming.device_time || previous.device_time;
      retained.position_is_current = false;
      retained.gps_fix_status = incoming.gps_fix_status || 'invalid';
      retained.fix_age_seconds = incoming.fix_age_seconds ?? null;
      return retained;
    }

    return incoming;
  });
}

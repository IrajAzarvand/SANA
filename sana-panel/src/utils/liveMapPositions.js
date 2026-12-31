function parseFixTimestamp(value) {
  if (typeof value !== 'string' || !value.trim()) return null;
  const timestamp = Date.parse(value);
  return Number.isFinite(timestamp) ? timestamp : null;
}

const LIVE_FIX_FRESHNESS_SECONDS = 300;
const LIVE_FIX_FUTURE_TOLERANCE_SECONDS = 60;

const POSITION_FIELDS = [
  'latitude',
  'longitude',
  'has_position',
  'position_is_current',
  'position_is_matched',
  'matched_at',
  'matched_route_shape',
  'animation_duration_ms',
  'speed',
  'heading',
  'device_time',
  'attributes',
  'gps_fix_status',
  'gps_update_status',
  'playout_pending',
  'display_delay_seconds',
  'fix_age_seconds',
  'status',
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

    // A delayed response may intentionally have no displayable point yet.
    // Keep the last marker target, but refresh receipt/connection metadata and
    // expose that the playout buffer is still waiting for a safe point.
    if (
      incoming.playout_pending === true
      && incoming.has_position !== true
      && previous.has_position === true
    ) {
      const retained = retainPositionFields(incoming, previous);
      retained.position_is_current = Boolean(incoming.position_is_current);
      retained.gps_fix_status = incoming.gps_fix_status || 'unknown';
      retained.gps_update_status = incoming.gps_update_status || 'unknown';
      retained.playout_pending = true;
      retained.display_delay_seconds = incoming.display_delay_seconds ?? previous.display_delay_seconds ?? 12;
      retained.fix_age_seconds = incoming.fix_age_seconds ?? null;
      retained.status = incoming.connection_status === 'offline'
        ? 'offline'
        : incoming.status || 'unknown';
      return retained;
    }

    if (
      previousFixTime !== null
      && (incomingFixTime === null || incomingFixTime < previousFixTime)
    ) {
      const retained = retainPositionFields(incoming, previous);
      const rawIncomingAge = incoming.fix_age_seconds;
      const incomingAge = rawIncomingAge == null || rawIncomingAge === ''
        ? null
        : Number(rawIncomingAge);
      const previousAge = incomingAge !== null
        && Number.isFinite(incomingAge)
        && incomingFixTime !== null
        ? incomingAge + ((incomingFixTime - previousFixTime) / 1000)
        : null;
      // A newer invalid fix may coexist with an older, still-usable marker
      // coordinate. An out-of-order response must never turn that invalid
      // latest fix back into a fresh GPS fix.
      const previousFixWasInvalid = previous.gps_fix_status === 'invalid';
      const previousIsCurrent = (
        !previousFixWasInvalid
        && previousAge !== null
        && previousAge >= -LIVE_FIX_FUTURE_TOLERANCE_SECONDS
        && previousAge <= LIVE_FIX_FRESHNESS_SECONDS
      );
      retained.position_is_current = previousIsCurrent;
      retained.gps_fix_status = previousFixWasInvalid
        ? 'invalid'
        : previousAge === null
          ? 'unknown'
          : previousIsCurrent ? 'current' : 'stale';
      retained.fix_age_seconds = previousAge === null ? null : Math.round(previousAge);
      if (incomingFixTime === null) {
        retained.gps_update_status = incoming.gps_update_status || 'missing';
        retained.playout_pending = Boolean(incoming.playout_pending);
        retained.display_delay_seconds = incoming.display_delay_seconds ?? previous.display_delay_seconds ?? 12;
      }
      retained.status = incoming.connection_status === 'offline'
        ? 'offline'
        : previousIsCurrent && incoming.connection_status === 'online'
          ? previous.status
          : 'unknown';
      return retained;
    }

    // An invalid newer fix must not erase the last usable marker coordinate.
    if (incoming.has_position !== true && previous.has_position === true) {
      const retained = retainPositionFields(incoming, previous);
      retained.device_time = incoming.device_time || previous.device_time;
      retained.position_is_current = Boolean(incoming.position_is_current);
      retained.gps_fix_status = incoming.gps_fix_status || 'invalid';
      retained.gps_update_status = incoming.gps_update_status || 'unknown';
      retained.playout_pending = Boolean(incoming.playout_pending);
      retained.display_delay_seconds = incoming.display_delay_seconds ?? previous.display_delay_seconds ?? 12;
      retained.fix_age_seconds = incoming.fix_age_seconds ?? null;
      retained.status = incoming.connection_status === 'offline'
        ? 'offline'
        : incoming.status || 'unknown';
      return retained;
    }

    if (previousFixTime !== null && incomingFixTime !== null && incomingFixTime > previousFixTime) {
      const fixGapMs = incomingFixTime - previousFixTime;
      return {
        ...incoming,
        // Match the marker transition to the real GPS-fix cadence, not the
        // faster API polling cadence. A later fix can then retarget smoothly.
        animation_duration_ms: Math.max(1000, Math.min(fixGapMs, 30000)),
      };
    }

    if (
      previousFixTime !== null
      && incomingFixTime === previousFixTime
      && previous.position_is_matched !== incoming.position_is_matched
    ) {
      // A late match may arrive after the raw fallback point has entered
      // playout. Correct that same fix promptly instead of replaying a full
      // GPS interval toward its snapped coordinate.
      return { ...incoming, animation_duration_ms: 1200 };
    }

    return incoming;
  });
}


/** Keep a followed marker moving across the GPS/worker update gap. */
export function getLiveMapAnimationDuration(refreshIntervalSeconds) {
  const seconds = Number(refreshIntervalSeconds);
  const refreshMs = Number.isFinite(seconds) && seconds > 0 ? seconds * 1000 : 5000;
  return refreshMs;
}

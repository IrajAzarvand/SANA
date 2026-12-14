import { sortReportHistoryPoints } from './reportMovementStats.js';

function hasUsableCoordinates(point) {
  if (point?.gps_valid === false) return false;
  const latitude = point?.matched_latitude ?? point?.latitude;
  const longitude = point?.matched_longitude ?? point?.longitude;
  if (latitude === null || latitude === undefined || longitude === null || longitude === undefined) return false;
  const lat = Number(latitude);
  const lng = Number(longitude);
  return Number.isFinite(lat) && Number.isFinite(lng)
    && lat >= -90 && lat <= 90 && lng >= -180 && lng <= 180;
}

/**
 * Preserve all telemetry rows for route segmentation, while restricting playback
 * and map markers to rows with usable coordinates.
 */
export function prepareReportHistoryPoints(points) {
  const routePoints = sortReportHistoryPoints(Array.isArray(points) ? points : []);
  return {
    routePoints,
    playbackPoints: routePoints.filter(hasUsableCoordinates),
  };
}

const DEFAULT_MAX_GAP_MS = 10 * 60 * 1000;
const DEFAULT_MAX_SPEED_KMH = 180;

function coordinatesFor(point) {
  if (point?.gps_valid === false) return null;
  const latitude = point?.matched_latitude ?? point?.latitude;
  const longitude = point?.matched_longitude ?? point?.longitude;
  if (latitude === null || latitude === undefined || longitude === null || longitude === undefined) {
    return null;
  }

  const lat = Number(latitude);
  const lng = Number(longitude);
  if (!Number.isFinite(lat) || !Number.isFinite(lng)
    || lat < -90 || lat > 90 || lng < -180 || lng > 180) {
    return null;
  }
  return [lat, lng];
}

function distanceKm(first, second) {
  const [lat1, lon1] = first.map((value) => value * Math.PI / 180);
  const [lat2, lon2] = second.map((value) => value * Math.PI / 180);
  const deltaLat = lat2 - lat1;
  const deltaLon = lon2 - lon1;
  const haversine = Math.sin(deltaLat / 2) ** 2
    + Math.cos(lat1) * Math.cos(lat2) * Math.sin(deltaLon / 2) ** 2;
  return 6371 * 2 * Math.atan2(Math.sqrt(haversine), Math.sqrt(1 - haversine));
}

function speedBandFor(value) {
  const speed = Number(value);
  if (!Number.isFinite(speed) || speed < 20) return { color: '#2563EB', speedBand: '0-20' };
  if (speed < 40) return { color: '#16A34A', speedBand: '20-40' };
  if (speed < 60) return { color: '#EAB308', speedBand: '40-60' };
  if (speed < 80) return { color: '#F97316', speedBand: '60-80' };
  return { color: '#DC2626', speedBand: '80+' };
}

/**
 * Build route geometry without drawing across telemetry gaps or impossible jumps.
 * The limits intentionally match the report distance calculation.
 */
export function buildReportRouteSegments(
  points,
  { maxGapMs = DEFAULT_MAX_GAP_MS, maxSpeedKmh = DEFAULT_MAX_SPEED_KMH } = {},
) {
  if (!Array.isArray(points) || points.length < 2) return [];

  const segments = [];
  let activeSegment = null;

  for (let index = 1; index < points.length; index += 1) {
    const previous = points[index - 1];
    const current = points[index];
    const previousTime = Date.parse(previous?.device_time);
    const currentTime = Date.parse(current?.device_time);
    const elapsedMs = currentTime - previousTime;
    const previousCoordinates = coordinatesFor(previous);
    const currentCoordinates = coordinatesFor(current);

    if (!Number.isFinite(previousTime) || !Number.isFinite(currentTime)
      || elapsedMs <= 0 || elapsedMs > maxGapMs
      || !previousCoordinates || !currentCoordinates) {
      activeSegment = null;
      continue;
    }

    const elapsedHours = elapsedMs / 3600000;
    const segmentSpeed = distanceKm(previousCoordinates, currentCoordinates) / elapsedHours;
    if (!Number.isFinite(segmentSpeed) || segmentSpeed > maxSpeedKmh) {
      activeSegment = null;
      continue;
    }

    const band = speedBandFor(current.speed ?? previous.speed ?? 0);
    const isContinuous = activeSegment
      && activeSegment.speedBand === band.speedBand
      && activeSegment.coordinates[activeSegment.coordinates.length - 1][0] === previousCoordinates[0]
      && activeSegment.coordinates[activeSegment.coordinates.length - 1][1] === previousCoordinates[1];

    if (isContinuous) {
      activeSegment.coordinates.push(currentCoordinates);
    } else {
      activeSegment = { ...band, coordinates: [previousCoordinates, currentCoordinates] };
      segments.push(activeSegment);
    }
  }

  return segments;
}

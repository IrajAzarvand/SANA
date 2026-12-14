const DEFAULT_MAX_GAP_MS = 10 * 60 * 1000;
const MIN_REPORTED_STOP_MS = 3 * 60 * 1000;

export function isReportPointMoving(point) {
  const speed = Number(point?.speed);
  return point?.motion === true || (Number.isFinite(speed) && speed >= 3);
}

export function sortReportHistoryPoints(points) {
  return [...points].sort((left, right) => {
    const leftTime = Date.parse(left?.device_time);
    const rightTime = Date.parse(right?.device_time);
    const leftValid = Number.isFinite(leftTime);
    const rightValid = Number.isFinite(rightTime);
    if (leftValid !== rightValid) return leftValid ? -1 : 1;
    if (leftValid && leftTime !== rightTime) return leftTime - rightTime;
    return Number(left?.id) - Number(right?.id);
  });
}

export function calculateReportMovementStats(points, maxGapMs = DEFAULT_MAX_GAP_MS) {
  let movingMs = 0;
  let stoppedMs = 0;
  let tripCount = 0;
  let ignoredGapCount = 0;
  let ignoredGapMs = 0;
  let wasMoving = false;
  let activeStop = null;
  const stops = [];

  const finishStop = () => {
    if (!activeStop) return;
    const duration = Date.parse(activeStop.end) - Date.parse(activeStop.start);
    if (Number.isFinite(duration) && duration >= MIN_REPORTED_STOP_MS) {
      stops.push({ ...activeStop, duration });
    }
    activeStop = null;
  };

  for (let index = 0; index < points.length; index += 1) {
    const point = points[index];
    const currentTime = Date.parse(point?.device_time);
    if (point?.gps_valid === false) {
      finishStop();
      wasMoving = false;
      continue;
    }
    if (!Number.isFinite(currentTime)) {
      finishStop();
      wasMoving = false;
      continue;
    }

    if (index > 0) {
      const previous = points[index - 1];
      const previousTime = Date.parse(previous?.device_time);
      const delta = currentTime - previousTime;

      if (previous?.gps_valid === false) {
        finishStop();
        wasMoving = false;
      } else if (!Number.isFinite(delta) || delta <= 0 || delta > maxGapMs) {
        if (Number.isFinite(delta) && delta > maxGapMs) {
          ignoredGapCount += 1;
          ignoredGapMs += delta;
        }
        finishStop();
        wasMoving = false;
      } else if (isReportPointMoving(previous)) {
        movingMs += delta;
      } else {
        stoppedMs += delta;
        if (!activeStop) {
          activeStop = {
            start: previous.device_time,
            end: point.device_time,
          };
        } else {
          activeStop.end = point.device_time;
        }
      }
    }

    const moving = isReportPointMoving(point);
    if (moving) {
      if (!wasMoving) tripCount += 1;
      finishStop();
    } else if (!activeStop) {
      activeStop = {
        start: point.device_time,
        end: point.device_time,
      };
    }
    wasMoving = moving;
  }

  finishStop();
  return {
    movingMs,
    stoppedMs,
    tripCount,
    ignoredGapCount,
    ignoredGapMs,
    stops: stops.sort((left, right) => right.duration - left.duration),
  };
}


function coordinatesForDistance(point) {
  if (point?.gps_valid === false) return null;
  const rawLatitude = point?.matched_latitude ?? point?.latitude;
  const rawLongitude = point?.matched_longitude ?? point?.longitude;
  if (rawLatitude === null || rawLatitude === undefined
    || rawLongitude === null || rawLongitude === undefined) return null;
  const latitude = Number(rawLatitude);
  const longitude = Number(rawLongitude);
  if (!Number.isFinite(latitude) || !Number.isFinite(longitude)
    || latitude < -90 || latitude > 90 || longitude < -180 || longitude > 180) {
    return null;
  }
  return [latitude, longitude];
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

/**
 * Estimate distance only between adjacent valid fixes. Explicit invalid GPS
 * markers break the interval so distance is never inferred across a bad fix.
 */
export function calculateReportDistanceKm(points, maxGapMs = DEFAULT_MAX_GAP_MS, maxSpeedKmh = 180) {
  let distance = 0;
  for (let index = 1; index < points.length; index += 1) {
    const previous = points[index - 1];
    const current = points[index];
    if (previous?.gps_valid === false || current?.gps_valid === false) continue;
    const previousTime = Date.parse(previous?.device_time);
    const currentTime = Date.parse(current?.device_time);
    const elapsedMs = currentTime - previousTime;
    if (!Number.isFinite(elapsedMs) || elapsedMs <= 0 || elapsedMs > maxGapMs) continue;
    const previousCoordinates = coordinatesForDistance(previous);
    const currentCoordinates = coordinatesForDistance(current);
    if (!previousCoordinates || !currentCoordinates) continue;
    const segmentKm = distanceKm(previousCoordinates, currentCoordinates);
    if (segmentKm / (elapsedMs / 3600000) <= maxSpeedKmh) distance += segmentKm;
  }
  return distance;
}

const DEFAULT_MAX_GAP_MS = 10 * 60 * 1000;
const MIN_REPORTED_STOP_MS = 3 * 60 * 1000;

export function isReportPointMoving(point) {
  const speed = Number(point?.speed);
  return point?.motion === true || (Number.isFinite(speed) && speed >= 3);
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
    const currentTime = Date.parse(point?.server_received_at);
    if (!Number.isFinite(currentTime)) {
      finishStop();
      wasMoving = false;
      continue;
    }

    if (index > 0) {
      const previous = points[index - 1];
      const previousTime = Date.parse(previous?.server_received_at);
      const delta = currentTime - previousTime;

      if (!Number.isFinite(delta) || delta <= 0 || delta > maxGapMs) {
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
            start: previous.server_received_at,
            end: point.server_received_at,
          };
        } else {
          activeStop.end = point.server_received_at;
        }
      }
    }

    const moving = isReportPointMoving(point);
    if (moving) {
      if (!wasMoving) tripCount += 1;
      finishStop();
    } else if (!activeStop) {
      activeStop = {
        start: point.server_received_at,
        end: point.server_received_at,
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

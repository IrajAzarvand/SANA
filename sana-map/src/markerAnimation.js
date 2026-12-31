const activeAnimations = new WeakMap();

export function decodeValhallaPolyline(encoded, precision = 6) {
  if (typeof encoded !== 'string' || !encoded) return [];
  const factor = 10 ** precision;
  const coordinates = [];
  let index = 0;
  let latitude = 0;
  let longitude = 0;

  const readValue = () => {
    let result = 0;
    let shift = 0;
    let byte;
    do {
      if (index >= encoded.length) return null;
      byte = encoded.charCodeAt(index++) - 63;
      if (byte < 0 || byte > 63 || shift > 30) return null;
      result |= (byte & 0x1f) << shift;
      shift += 5;
    } while (byte >= 0x20);
    return (result & 1) ? ~(result >> 1) : (result >> 1);
  };

  while (index < encoded.length) {
    const latitudeDelta = readValue();
    const longitudeDelta = readValue();
    if (latitudeDelta === null || longitudeDelta === null) return [];
    latitude += latitudeDelta;
    longitude += longitudeDelta;
    const point = [latitude / factor, longitude / factor];
    if (Number.isFinite(point[0]) && Number.isFinite(point[1])
      && point[0] >= -90 && point[0] <= 90
      && point[1] >= -180 && point[1] <= 180) {
      coordinates.push(point);
    } else {
      return [];
    }
  }
  return coordinates;
}

function distanceMeters(first, second) {
  const radians = Math.PI / 180;
  const lat1 = first[0] * radians;
  const lat2 = second[0] * radians;
  const deltaLat = (second[0] - first[0]) * radians;
  const deltaLng = (second[1] - first[1]) * radians;
  const a = Math.sin(deltaLat / 2) ** 2
    + Math.cos(lat1) * Math.cos(lat2) * Math.sin(deltaLng / 2) ** 2;
  return 6371000 * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

function projectPointToSegment(point, start, end) {
  const radians = Math.PI / 180;
  const referenceLatitude = ((start[0] + end[0] + point[0]) / 3) * radians;
  const scaleX = Math.cos(referenceLatitude);
  const startX = start[1] * radians * scaleX;
  const startY = start[0] * radians;
  const endX = end[1] * radians * scaleX;
  const endY = end[0] * radians;
  const pointX = point[1] * radians * scaleX;
  const pointY = point[0] * radians;
  const deltaX = endX - startX;
  const deltaY = endY - startY;
  const lengthSquared = deltaX * deltaX + deltaY * deltaY;
  const ratio = lengthSquared > 0
    ? Math.max(0, Math.min(1, ((pointX - startX) * deltaX + (pointY - startY) * deltaY) / lengthSquared))
    : 0;
  const projected = [
    start[0] + (end[0] - start[0]) * ratio,
    start[1] + (end[1] - start[1]) * ratio,
  ];
  return { projected, ratio, distance: distanceMeters(point, projected) };
}

function nearestPathProjection(path, cumulativeDistances, point) {
  let nearest = null;
  for (let index = 0; index < path.length - 1; index += 1) {
    const projection = projectPointToSegment(point, path[index], path[index + 1]);
    if (!nearest || projection.distance < nearest.distance) {
      const segmentLength = cumulativeDistances[index + 1] - cumulativeDistances[index];
      nearest = {
        ...projection,
        along: cumulativeDistances[index] + segmentLength * projection.ratio,
      };
    }
  }
  return nearest;
}

/**
 * Choose a safe transition for a followed vehicle. Road interpolation is used
 * only when both GPS fixes are close to the current matched shape. A small
 * mismatch gets a brief visual correction; a large mismatch snaps to the new
 * GPS fix instead of drawing a long, misleading straight-line movement.
 */
export function getFollowedMarkerTransition(from, to, path, requestedDuration = 1000) {
  if (Array.isArray(path) && path.length >= 2) {
    const cumulativeDistances = [0];
    for (let index = 1; index < path.length; index += 1) {
      cumulativeDistances.push(
        cumulativeDistances[index - 1] + distanceMeters(path[index - 1], path[index]),
      );
    }
    const start = nearestPathProjection(path, cumulativeDistances, from);
    const end = nearestPathProjection(path, cumulativeDistances, to);
    if (start && end && start.distance <= 25 && end.distance <= 25) {
      return { mode: 'road', duration: Math.max(0, Number(requestedDuration) || 0) };
    }
  }

  const gap = distanceMeters(from, to);
  const requested = Number(requestedDuration);
  const requestedMs = Number.isFinite(requested) && requested > 0 ? requested : 1000;
  // A GPS-only transition is expected when the asynchronous matcher or route
  // service has not produced geometry yet. Allow realistic movement based on
  // the elapsed GPS-fix interval instead of imposing the old 120m snap limit.
  const hasRoute = Array.isArray(path) && path.length >= 2;
  const maximumPlausibleGap = Math.max(120, 100 + (requestedMs / 1000) * 80);
  if (
    !Number.isFinite(gap)
    || gap < 1
    || (hasRoute ? gap > 120 : gap > maximumPlausibleGap)
  ) {
    return { mode: 'snap', duration: 0 };
  }
  return {
    mode: 'short',
    duration: hasRoute
      ? Math.min(1200, Math.max(700, requestedMs))
      : Math.min(5000, Math.max(700, requestedMs)),
  };
}

/** Interpolate by distance along a Valhalla road shape, falling back to a short chord. */
export function interpolateAlongPath(from, to, path, progress) {
  const linear = () => [
    from[0] + (to[0] - from[0]) * progress,
    from[1] + (to[1] - from[1]) * progress,
  ];
  if (!Array.isArray(path) || path.length < 2) return linear();

  const cumulativeDistances = [0];
  for (let index = 1; index < path.length; index += 1) {
    cumulativeDistances.push(
      cumulativeDistances[index - 1] + distanceMeters(path[index - 1], path[index]),
    );
  }
  const start = nearestPathProjection(path, cumulativeDistances, from);
  const end = nearestPathProjection(path, cumulativeDistances, to);
  if (!start || !end || start.distance > 25 || end.distance > 25) return linear();

  const forward = start.along <= end.along;
  const first = forward ? start : end;
  const last = forward ? end : start;
  const middle = [];
  for (let index = 1; index < path.length - 1; index += 1) {
    if (cumulativeDistances[index] > first.along && cumulativeDistances[index] < last.along) {
      middle.push(path[index]);
    }
  }
  if (!forward) middle.reverse();

  const points = [from, start.projected, ...middle, end.projected, to]
    .filter((point, index, values) => (
      index === 0 || distanceMeters(values[index - 1], point) > 0.01
    ));
  const lengths = [];
  let total = 0;
  for (let index = 1; index < points.length; index += 1) {
    const length = distanceMeters(points[index - 1], points[index]);
    lengths.push(length);
    total += length;
  }
  if (!Number.isFinite(total) || total < 0.5) return linear();

  let remaining = total * Math.max(0, Math.min(1, progress));
  for (let index = 0; index < lengths.length; index += 1) {
    const length = lengths[index];
    if (remaining <= length || index === lengths.length - 1) {
      const ratio = length > 0 ? Math.min(1, remaining / length) : 1;
      return [
        points[index][0] + (points[index + 1][0] - points[index][0]) * ratio,
        points[index][1] + (points[index + 1][1] - points[index][1]) * ratio,
      ];
    }
    remaining -= length;
  }
  return to;
}

/**
 * Select the route segment nearest to a marker's target position.
 * Report routes can contain several color bands or disconnected segments;
 * choosing the first segment for a device can send interpolation to an old
 * part of the journey and make the marker jump.
 */
export function getRouteCoordinatesForPosition(routeSegments, position) {
  if (!Array.isArray(routeSegments) || !position) return null;
  const target = [Number(position.latitude), Number(position.longitude)];
  if (!target.every(Number.isFinite)) return null;
  const deviceId = String(position.device_id);
  let nearest = null;
  routeSegments.forEach((segment) => {
    if (String(segment?.device_id) !== deviceId
      || !Array.isArray(segment.coordinates)
      || segment.coordinates.length < 2) return;
    const cumulativeDistances = [0];
    for (let index = 1; index < segment.coordinates.length; index += 1) {
      cumulativeDistances.push(
        cumulativeDistances[index - 1]
          + distanceMeters(segment.coordinates[index - 1], segment.coordinates[index]),
      );
    }
    const projection = nearestPathProjection(segment.coordinates, cumulativeDistances, target);
    if (projection && (!nearest || projection.distance < nearest.distance)) {
      nearest = { distance: projection.distance, coordinates: segment.coordinates };
    }
  });
  return nearest && nearest.distance <= 25 ? nearest.coordinates : null;
}

export function getFollowedPosition(positions, followPosition) {
  if (!followPosition || !Array.isArray(positions) || !positions.length) return null;
  const validPositions = positions.filter((item) => (
    item.latitude !== null && item.latitude !== undefined && item.latitude !== ''
    && item.longitude !== null && item.longitude !== undefined && item.longitude !== ''
    && Number.isFinite(Number(item.latitude)) && Number.isFinite(Number(item.longitude))
    && Number(item.latitude) >= -90 && Number(item.latitude) <= 90
    && Number(item.longitude) >= -180 && Number(item.longitude) <= 180
  ));
  if (followPosition === true) {
    return validPositions.length === 1 ? validPositions[0] : null;
  }
  return validPositions.find((item) => String(item.device_id) === String(followPosition)) || null;
}

function centerMapOn(map, lat, lng, zoom) {
  if (!map) return;
  if (Number.isFinite(zoom) && zoom !== map.getZoom()) {
    map.setView([lat, lng], zoom, { animate: false });
    return;
  }
  map.panTo([lat, lng], { animate: false, noMoveStart: true });
}

/**
 * Animate a Leaflet marker between GPS positions without changing the stored
 * coordinates. A newer target cancels the previous animation at its current
 * interpolated position, preventing visible jumps when updates arrive early.
 *
 * When keepCentered is set, the map pans with the marker so the icon stays in
 * the middle of the viewport and only heading/icon changes are visible.
 */
export function animateLeafletMarker(marker, target, duration = 10000, options = {}) {
  if (!marker || !Array.isArray(target)) return;
  const to = { lat: Number(target[0]), lng: Number(target[1]) };
  if (!Number.isFinite(to.lat) || !Number.isFinite(to.lng)) return;

  const map = options.map;
  const keepCentered = Boolean(options.keepCentered && map);

  const previousAnimation = activeAnimations.get(marker);
  // A repeated API response for the same GPS fix must not restart the
  // in-flight animation; doing so continually resets progress and makes the
  // marker crawl or appear to pause between refreshes.
  if (previousAnimation?.target
    && previousAnimation.target.lat === to.lat
    && previousAnimation.target.lng === to.lng) return;
  if (previousAnimation) {
    cancelAnimationFrame(previousAnimation.frameId ?? previousAnimation);
  }

  const fromLatLng = marker.getLatLng();
  const from = { lat: fromLatLng.lat, lng: fromLatLng.lng };
  const apply = (lat, lng) => {
    marker.setLatLng([lat, lng]);
    if (keepCentered) centerMapOn(map, lat, lng);
  };

  const routeCoordinates = options.routeCoordinates;
  const followedTransition = keepCentered
    ? getFollowedMarkerTransition(
      [from.lat, from.lng],
      [to.lat, to.lng],
      routeCoordinates,
      duration,
    )
    : null;
  const total = followedTransition
    ? followedTransition.duration
    : Math.max(0, Number(duration) || 0);
  if (followedTransition?.mode === 'snap') {
    apply(to.lat, to.lng);
    activeAnimations.delete(marker);
    return;
  }
  if (total <= 0 || (from.lat === to.lat && from.lng === to.lng)) {
    apply(to.lat, to.lng);
    activeAnimations.delete(marker);
    return;
  }

  let frameId = null;
  const startedAt = performance.now();
  const tick = (now) => {
    const progress = Math.min(1, (now - startedAt) / total);
    // Linear interpolation avoids the repeated slow-down/speed-up feeling
    // when the next GPS point arrives and the animation is retargeted.
    const eased = progress;
    const [latitude, longitude] = interpolateAlongPath(
      [from.lat, from.lng],
      [to.lat, to.lng],
      followedTransition?.mode === 'short' ? [] : routeCoordinates,
      eased,
    );
    apply(latitude, longitude);
    if (progress < 1) {
      frameId = requestAnimationFrame(tick);
      activeAnimations.set(marker, { frameId, target: to });
    } else {
      activeAnimations.delete(marker);
    }
  };

  frameId = requestAnimationFrame(tick);
  activeAnimations.set(marker, { frameId, target: to });
}

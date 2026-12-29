export function interpolateHeading(from, to, progress) {
  const start = ((Number(from) || 0) % 360 + 360) % 360;
  const end = ((Number(to) || 0) % 360 + 360) % 360;
  const delta = ((end - start + 540) % 360) - 180;
  return (start + delta * Math.max(0, Math.min(1, progress)) + 360) % 360;
}

export function getVehicleSpriteWidth(length, imageWidth, imageHeight) {
  const validLength = Math.max(0, Number(length) || 0);
  const validWidth = Number(imageWidth);
  const validHeight = Number(imageHeight);
  if (!Number.isFinite(validWidth) || !Number.isFinite(validHeight) || validWidth <= 0 || validHeight <= 0) {
    return 0;
  }
  return validLength * (validHeight / validWidth);
}

export function getNextInstanceCapacity(currentCapacity, requiredCount) {
  const current = Math.max(1, Math.floor(Number(currentCapacity) || 1));
  const required = Math.max(0, Math.ceil(Number(requiredCount) || 0));
  let capacity = current;
  while (capacity < required) capacity *= 2;
  return capacity;
}

// The sedan artwork's nose points down-right in image coordinates (45°
// clockwise from its long axis). In the map's Mercator plane, +X is east
// and -Y is north. GPS headings are clockwise from north, so subtract the
// artwork's 45° source angle and rotate in map space. MapLibre's projection
// then applies camera bearing/pitch consistently; do not add camera bearing
// here or the marker would be rotated twice when the map itself rotates.
export function getVehicleSpriteRotation(heading) {
  const normalizedHeading = ((Number(heading) || 0) % 360 + 360) % 360;
  return ((normalizedHeading - 45) * Math.PI) / 180;
}

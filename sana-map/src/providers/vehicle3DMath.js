export function interpolateHeading(from, to, progress) {
  const start = ((Number(from) || 0) % 360 + 360) % 360;
  const end = ((Number(to) || 0) % 360 + 360) % 360;
  const delta = ((end - start + 540) % 360) - 180;
  return (start + delta * Math.max(0, Math.min(1, progress)) + 360) % 360;
}

export function getDirectionalArrowScale(zoom, arrowLength = 1.64, targetPixelLength = 38) {
  const numericZoom = Number(zoom);
  const numericLength = Number(arrowLength);
  const numericTarget = Number(targetPixelLength);
  if (
    !Number.isFinite(numericZoom)
    || !Number.isFinite(numericLength)
    || !Number.isFinite(numericTarget)
    || numericLength <= 0
    || numericTarget <= 0
  ) {
    return 0;
  }
  const safeZoom = Math.max(0, Math.min(24, numericZoom));
  return numericTarget / ((512 * (2 ** safeZoom)) * numericLength);
}

export function getDirectionalArrowRotation(heading) {
  const normalizedHeading = ((Number(heading) || 0) % 360 + 360) % 360;
  return (normalizedHeading * Math.PI) / 180;
}

export function getNextInstanceCapacity(currentCapacity, requiredCount) {
  const current = Math.max(1, Math.floor(Number(currentCapacity) || 1));
  const required = Math.max(0, Math.ceil(Number(requiredCount) || 0));
  let capacity = current;
  while (capacity < required) capacity *= 2;
  return capacity;
}

export function interpolateHeading(from, to, progress) {
  const start = ((Number(from) || 0) % 360 + 360) % 360;
  const end = ((Number(to) || 0) % 360 + 360) % 360;
  const delta = ((end - start + 540) % 360) - 180;
  return (start + delta * Math.max(0, Math.min(1, progress)) + 360) % 360;
}

export function getNextInstanceCapacity(currentCapacity, requiredCount) {
  const current = Math.max(1, Math.floor(Number(currentCapacity) || 1));
  const required = Math.max(0, Math.ceil(Number(requiredCount) || 0));
  let capacity = current;
  while (capacity < required) capacity *= 2;
  return capacity;
}

// The generated sedan artwork points diagonally down-right. Rotate that
// artwork so GPS heading zero (north) aligns with the map's north axis.
export function getVehicleSpriteRotation(heading) {
  const radians = ((Number(heading) || 0) * Math.PI) / 180;
  return Math.PI + radians - 0.9;
}

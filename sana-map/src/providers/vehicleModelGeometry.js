export function closeCounterClockwiseRing(points) {
  const ring = points.map(([longitude, latitude]) => [longitude, latitude]);
  let twiceArea = 0;
  for (let index = 0; index < ring.length; index += 1) {
    const current = ring[index];
    const next = ring[(index + 1) % ring.length];
    twiceArea += current[0] * next[1] - next[0] * current[1];
  }

  // GeoJSON exterior rings must be counter-clockwise. Vehicle components
  // have different source winding, so reverse only clockwise rings.
  if (twiceArea < 0) ring.reverse();
  if (ring.length && (
    ring[0][0] !== ring[ring.length - 1][0]
    || ring[0][1] !== ring[ring.length - 1][1]
  )) {
    ring.push([...ring[0]]);
  }
  return ring;
}

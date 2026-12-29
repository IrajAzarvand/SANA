export function interpolateHeading(from, to, progress) {
  const start = ((Number(from) || 0) % 360 + 360) % 360;
  const end = ((Number(to) || 0) % 360 + 360) % 360;
  const delta = ((end - start + 540) % 360) - 180;
  return (start + delta * Math.max(0, Math.min(1, progress)) + 360) % 360;
}

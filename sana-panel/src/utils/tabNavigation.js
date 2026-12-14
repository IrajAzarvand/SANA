export function getNextTabIndex({
  key,
  currentIndex,
  count,
  orientation = 'horizontal',
  dir = 'rtl',
}) {
  if (!Number.isInteger(count) || count <= 0) return null;

  if (key === 'Home') return 0;
  if (key === 'End') return count - 1;

  let delta = 0;
  if (orientation === 'vertical') {
    if (key === 'ArrowDown') delta = 1;
    else if (key === 'ArrowUp') delta = -1;
    else return null;
  } else if (key === 'ArrowRight') {
    delta = dir === 'rtl' ? -1 : 1;
  } else if (key === 'ArrowLeft') {
    delta = dir === 'rtl' ? 1 : -1;
  } else {
    return null;
  }

  const safeIndex = Number.isInteger(currentIndex) ? currentIndex : 0;
  return (safeIndex + delta + count) % count;
}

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

  const safeIndex = Number.isInteger(currentIndex) ? currentIndex : 0;
  if (orientation === 'vertical') {
    if (key === 'ArrowDown') return (safeIndex + 1) % count;
    if (key === 'ArrowUp') return (safeIndex - 1 + count) % count;
    return null;
  }

  if (key === 'ArrowRight') {
    return (safeIndex + (dir === 'rtl' ? -1 : 1) + count) % count;
  }
  if (key === 'ArrowLeft') {
    return (safeIndex + (dir === 'rtl' ? 1 : -1) + count) % count;
  }
  return null;
}

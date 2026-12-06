export function isCommandPaletteShortcut(event) {
  return Boolean(
    event
    && (event.ctrlKey || event.metaKey)
    && !event.altKey
    && !event.shiftKey
    && !event.repeat
    && !event.isComposing
    && typeof event.key === 'string'
    && event.key.toLowerCase() === 'k'
  );
}

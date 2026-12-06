export function getResponsivePopupPosition({
  anchorRect,
  viewportWidth,
  viewportHeight,
  popupWidth = 300,
  popupHeight = 380,
  margin = 8,
  gap = 8,
}) {
  const width = Math.max(0, Math.min(popupWidth, viewportWidth - margin * 2));
  const left = Math.min(
    Math.max(margin, anchorRect.right - width),
    Math.max(margin, viewportWidth - margin - width),
  );

  const spaceBelow = Math.max(0, viewportHeight - margin - anchorRect.bottom - gap);
  const spaceAbove = Math.max(0, anchorRect.top - margin - gap);
  const placeBelow = spaceBelow >= popupHeight || spaceBelow >= spaceAbove;
  const availableHeight = placeBelow ? spaceBelow : spaceAbove;
  const maxHeight = Math.min(popupHeight, availableHeight);
  const top = placeBelow
    ? anchorRect.bottom + gap
    : anchorRect.top - gap - maxHeight;

  return {
    top: Math.max(margin, Math.min(top, viewportHeight - margin - maxHeight)),
    left,
    width,
    maxHeight,
  };
}

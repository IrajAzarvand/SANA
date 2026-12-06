import test from 'node:test';
import assert from 'node:assert/strict';
import { getResponsivePopupPosition } from './responsivePopupPosition.js';

test('keeps the popup inside the horizontal viewport on narrow screens', () => {
  const position = getResponsivePopupPosition({
    anchorRect: { top: 40, bottom: 60, right: 310 },
    viewportWidth: 320,
    viewportHeight: 700,
  });

  assert.equal(position.width, 300);
  assert.equal(position.left, 10);
  assert.ok(position.left + position.width <= 312);
});

test('opens below the input when the full popup fits', () => {
  const position = getResponsivePopupPosition({
    anchorRect: { top: 40, bottom: 60, right: 500 },
    viewportWidth: 800,
    viewportHeight: 700,
  });

  assert.equal(position.top, 68);
  assert.equal(position.left, 200);
  assert.equal(position.maxHeight, 380);
});

test('opens above the input when there is more room above', () => {
  const position = getResponsivePopupPosition({
    anchorRect: { top: 300, bottom: 320, right: 500 },
    viewportWidth: 800,
    viewportHeight: 600,
  });

  assert.equal(position.top, 8);
  assert.equal(position.maxHeight, 284);
});

test('limits popup height and keeps it visible in a short viewport', () => {
  const position = getResponsivePopupPosition({
    anchorRect: { top: 80, bottom: 100, right: 300 },
    viewportWidth: 320,
    viewportHeight: 200,
  });

  assert.equal(position.maxHeight, 84);
  assert.equal(position.top, 108);
  assert.ok(position.top + position.maxHeight <= 192);
});

test('uses the larger available side when neither side fits the requested height', () => {
  const position = getResponsivePopupPosition({
    anchorRect: { top: 220, bottom: 240, right: 500 },
    viewportWidth: 800,
    viewportHeight: 500,
  });

  assert.equal(position.maxHeight, 244);
  assert.equal(position.top, 248);
});

import test from 'node:test';
import assert from 'node:assert/strict';
import { isCommandPaletteShortcut } from './commandPaletteShortcut.js';

test('accepts Ctrl+K and Meta+K regardless of letter case', () => {
  assert.equal(isCommandPaletteShortcut({ ctrlKey: true, key: 'k' }), true);
  assert.equal(isCommandPaletteShortcut({ metaKey: true, key: 'K' }), true);
});

test('rejects repeated keydown events to avoid toggling the palette repeatedly', () => {
  assert.equal(isCommandPaletteShortcut({ ctrlKey: true, key: 'k', repeat: true }), false);
});

test('rejects modified shortcuts other than Ctrl or Meta', () => {
  assert.equal(isCommandPaletteShortcut({ ctrlKey: true, shiftKey: true, key: 'k' }), false);
  assert.equal(isCommandPaletteShortcut({ metaKey: true, altKey: true, key: 'k' }), false);
  assert.equal(isCommandPaletteShortcut({ key: 'k' }), false);
});

test('rejects shortcuts during IME composition and unrelated keys', () => {
  assert.equal(isCommandPaletteShortcut({ ctrlKey: true, isComposing: true, key: 'k' }), false);
  assert.equal(isCommandPaletteShortcut({ ctrlKey: true, key: 'j' }), false);
  assert.equal(isCommandPaletteShortcut(null), false);
});

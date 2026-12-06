import test from 'node:test';
import assert from 'node:assert/strict';
import { shouldSkipTextNode, toPersianDigits } from './persianDigits.js';

function textNode(parentElement, nodeValue = 'IMEI 123456789012345') {
  return { parentElement, nodeValue };
}

test('converts ordinary displayed numbers to Persian digits', () => {
  assert.equal(toPersianDigits('سرعت 123.5 km/h'), 'سرعت ۱۲۳.۵ km/h');
});

test('does not convert text inside form controls', () => {
  const node = textNode({ tagName: 'INPUT', isContentEditable: false, closest: () => null });
  assert.equal(shouldSkipTextNode(node), true);
});

test('does not convert editable content', () => {
  const node = textNode({ tagName: 'DIV', isContentEditable: true, closest: () => null });
  assert.equal(shouldSkipTextNode(node), true);
});

test('does not convert technical text under a latin-digits boundary', () => {
  const node = textNode({
    tagName: 'SPAN',
    isContentEditable: false,
    closest: (selector) => selector === '[data-latin-digits="true"]' ? {} : null,
  });
  assert.equal(shouldSkipTextNode(node), true);
});

test('continues converting ordinary non-editable text nodes', () => {
  const node = textNode({
    tagName: 'SPAN',
    isContentEditable: false,
    closest: () => null,
  });
  assert.equal(shouldSkipTextNode(node), false);
});

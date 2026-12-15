import test from 'node:test';
import assert from 'node:assert/strict';
import { getNextTabIndex } from './tabNavigation.js';

test('horizontal tabs follow visual direction in RTL', () => {
  assert.equal(getNextTabIndex({ key: 'ArrowLeft', currentIndex: 0, count: 3, dir: 'rtl' }), 1);
  assert.equal(getNextTabIndex({ key: 'ArrowRight', currentIndex: 1, count: 3, dir: 'rtl' }), 0);
});

test('horizontal tabs follow visual direction in LTR', () => {
  assert.equal(getNextTabIndex({ key: 'ArrowRight', currentIndex: 0, count: 3, dir: 'ltr' }), 1);
  assert.equal(getNextTabIndex({ key: 'ArrowLeft', currentIndex: 1, count: 3, dir: 'ltr' }), 0);
});

test('vertical tabs use up and down arrows', () => {
  assert.equal(getNextTabIndex({ key: 'ArrowDown', currentIndex: 2, count: 3, orientation: 'vertical' }), 0);
  assert.equal(getNextTabIndex({ key: 'ArrowUp', currentIndex: 0, count: 3, orientation: 'vertical' }), 2);
});

test('Home and End move to the first and last tab', () => {
  assert.equal(getNextTabIndex({ key: 'Home', currentIndex: 2, count: 4 }), 0);
  assert.equal(getNextTabIndex({ key: 'End', currentIndex: 0, count: 4 }), 3);
});

test('unsupported keys and empty tab lists do not move focus', () => {
  assert.equal(getNextTabIndex({ key: 'Enter', currentIndex: 0, count: 3 }), null);
  assert.equal(getNextTabIndex({ key: 'ArrowDown', currentIndex: 0, count: 0 }), null);
});

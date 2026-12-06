import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequestSequence } from './requestSequence.js';

test('only the newest request is allowed to update hook state', () => {
  const requests = createRequestSequence();
  const first = requests.next();
  const second = requests.next();

  assert.equal(requests.isCurrent(first), false);
  assert.equal(requests.isCurrent(second), true);
});

test('dependency changes and unmounts invalidate pending requests', () => {
  const requests = createRequestSequence();
  const pending = requests.next();

  requests.invalidate();

  assert.equal(requests.isCurrent(pending), false);
});

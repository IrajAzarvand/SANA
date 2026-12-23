import test from 'node:test';
import assert from 'node:assert/strict';
import { getContractEditRemoveDeviceIds } from './subscriptionEdit.js';

test('normal edit action without a device ID produces an empty removal list', () => {
  assert.deepEqual(getContractEditRemoveDeviceIds(), []);
  assert.deepEqual(getContractEditRemoveDeviceIds(null), []);
});

test('device-row shortcut preserves the selected positive integer device ID', () => {
  assert.deepEqual(getContractEditRemoveDeviceIds(42), [42]);
});

test('click event objects are rejected and cannot enter the API payload', () => {
  const button = { tagName: 'BUTTON' };
  button.self = button;
  const removeDeviceIds = getContractEditRemoveDeviceIds(button);
  const payload = { remove_device_ids: removeDeviceIds };

  assert.deepEqual(removeDeviceIds, []);
  assert.doesNotThrow(() => JSON.stringify(payload));
});

test('window-like objects are rejected and cannot enter the API payload', () => {
  const windowLike = {};
  windowLike.window = windowLike;
  const payload = {
    remove_device_ids: getContractEditRemoveDeviceIds(windowLike),
  };

  assert.deepEqual(payload.remove_device_ids, []);
  assert.doesNotThrow(() => JSON.stringify(payload));
});

test('non-integer, numeric-string, zero, and negative values are rejected', () => {
  for (const value of ['42', 42.5, 0, -1, NaN, Infinity]) {
    assert.deepEqual(getContractEditRemoveDeviceIds(value), []);
  }
});

import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildContractDeviceBatch,
  getContractEditRemoveDeviceIds,
  isValidContractDeviceDateRange,
} from './subscriptionEdit.js';

test('device batch contains every unique positive selected ID with shared dates', () => {
  assert.deepEqual(
    buildContractDeviceBatch(['12', 13, '12'], '2026-12-01', '2026-12-31'),
    [
      { device_id: 12, start_date: '2026-12-01', end_date: '2026-12-31' },
      { device_id: 13, start_date: '2026-12-01', end_date: '2026-12-31' },
    ],
  );
});

test('device batch excludes already staged and invalid IDs', () => {
  assert.deepEqual(
    buildContractDeviceBatch(['12', '13', 0, -2, 'invalid', 13], '2026-12-01', '2026-12-31', [12]),
    [{ device_id: 13, start_date: '2026-12-01', end_date: '2026-12-31' }],
  );
});

test('non-array selection produces an empty device batch', () => {
  assert.deepEqual(buildContractDeviceBatch(null, '2026-12-01', '2026-12-31'), []);
});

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
  const payload = { remove_device_ids: getContractEditRemoveDeviceIds(windowLike) };
  assert.deepEqual(payload.remove_device_ids, []);
  assert.doesNotThrow(() => JSON.stringify(payload));
});

test('non-integer, numeric-string, zero, and negative values are rejected', () => {
  for (const value of ['42', 42.5, 0, -1, NaN, Infinity]) {
    assert.deepEqual(getContractEditRemoveDeviceIds(value), []);
  }
});

test('contract device date range accepts the contract boundaries', () => {
  assert.equal(
    isValidContractDeviceDateRange('2026-12-01', '2026-12-31', '2026-12-01', '2026-12-31'),
    true,
  );
});

test('contract device date range rejects missing, reversed, and out-of-contract dates', () => {
  assert.equal(isValidContractDeviceDateRange('', '2026-12-20', '2026-12-01', '2026-12-31'), false);
  assert.equal(isValidContractDeviceDateRange('2026-12-21', '2026-12-20', '2026-12-01', '2026-12-31'), false);
  assert.equal(isValidContractDeviceDateRange('2026-11-30', '2026-12-20', '2026-12-01', '2026-12-31'), false);
  assert.equal(isValidContractDeviceDateRange('2026-12-02', '2027-01-01', '2026-12-01', '2026-12-31'), false);
});

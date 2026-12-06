import test from 'node:test';
import assert from 'node:assert/strict';

import {
  buildTraccarEventDetails,
  TRACCAR_ATTRIBUTE_LABELS,
} from './traccarAttributes.js';

test('buildTraccarEventDetails exposes Traccar event metadata and every attribute', () => {
  const details = buildTraccarEventDetails({
    id: '707',
    traccar_device_id: 42,
    position_id: 9001,
    geofence_id: 17,
    maintenance_id: 23,
    attributes: {
      ignition: true,
      sat: 0,
      customProtocolValue: { nested: ['raw', 7] },
      emptyValue: null,
    },
  });

  assert.deepEqual(details.slice(0, 5).map((entry) => entry.key), [
    'id',
    'deviceId',
    'positionId',
    'geofenceId',
    'maintenanceId',
  ]);
  assert.equal(details.find((entry) => entry.key === 'ignition').label, TRACCAR_ATTRIBUTE_LABELS.ignition);
  assert.equal(details.find((entry) => entry.key === 'ignition').value, 'بله');
  assert.equal(details.find((entry) => entry.key === 'sat').value, '0');
  assert.equal(details.find((entry) => entry.key === 'customProtocolValue').label, 'customProtocolValue');
  assert.equal(details.find((entry) => entry.key === 'customProtocolValue').value, '{\n  "nested": [\n    "raw",\n    7\n  ]\n}');
  assert.equal(details.find((entry) => entry.key === 'emptyValue').value, '—');
});

test('buildTraccarEventDetails safely handles missing or invalid attributes', () => {
  assert.deepEqual(buildTraccarEventDetails({ attributes: null }), []);
  assert.deepEqual(buildTraccarEventDetails({ attributes: ['not', 'an', 'object'] }), []);
});

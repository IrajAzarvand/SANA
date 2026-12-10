import test from 'node:test';
import assert from 'node:assert/strict';
import { getDeviceClusters } from '../../../sana-map/src/deviceClusters.js';

function makeMap() {
  return {
    getZoom: () => 5,
    project: ([latitude, longitude]) => ({
      x: Number(longitude) * 10,
      y: Number(latitude) * 10,
    }),
    unproject: ([x, y]) => ({ lat: y / 10, lng: x / 10 }),
  };
}

function device(deviceId, x, y) {
  return {
    device_id: deviceId,
    latitude: y,
    longitude: x,
    status: 'stopped',
  };
}

test('groups nearby devices and keeps distant groups separate', () => {
  const clusters = getDeviceClusters(makeMap(), [
    device(1, 0, 0),
    device(2, 3, 3),
    device(3, 30, 30),
    device(4, 33, 33),
  ]);

  const groups = clusters
    .map((cluster) => cluster.positions.map((item) => item.device_id).sort())
    .sort((left, right) => left[0] - right[0]);

  assert.deepEqual(groups, [[1, 2], [3, 4]]);
});

test('preserves transitive clusters across adjacent spatial buckets', () => {
  const clusters = getDeviceClusters(makeMap(), [
    device(1, 0, 0),
    device(2, 5.5, 0),
    device(3, 11, 0),
  ]);

  assert.equal(clusters.length, 1);
  assert.deepEqual(
    clusters[0].positions.map((item) => item.device_id).sort(),
    [1, 2, 3],
  );
});

test('keeps the followed device outside a cluster', () => {
  const clusters = getDeviceClusters(makeMap(), [
    device(1, 0, 0),
    device(2, 1, 1),
    device(3, 2, 2),
  ], '1');

  const followed = clusters.find((cluster) => cluster.type === 'device');
  const grouped = clusters.find((cluster) => cluster.type === 'cluster');

  assert.equal(followed.position.device_id, 1);
  assert.deepEqual(
    grouped.positions.map((item) => item.device_id).sort(),
    [2, 3],
  );
});

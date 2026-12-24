import assert from 'node:assert/strict';
import test from 'node:test';

import { mergeLiveMapPositions } from './liveMapPositions.js';

const freshPosition = {
  device_id: 33,
  latitude: 36.1,
  longitude: 49.2,
  has_position: true,
  position_is_current: true,
  gps_fix_status: 'current',
  device_time: '2026-12-24T10:00:00Z',
  connection_status: 'online',
  status: 'moving',
  speed: 42,
  attributes: { motion: true },
};

test('delayed historical fixes never move an existing live marker backwards', () => {
  const delayed = {
    ...freshPosition,
    latitude: 35.1,
    longitude: 48.1,
    device_time: '2026-12-12T10:00:00Z',
    last_seen: '2026-12-24T10:01:00Z',
    connection_status: 'online',
    status: 'unknown',
    gps_fix_status: 'stale',
    fix_age_seconds: 12 * 24 * 60 * 60,
  };

  const [merged] = mergeLiveMapPositions([freshPosition], [delayed]);

  assert.equal(merged.latitude, freshPosition.latitude);
  assert.equal(merged.longitude, freshPosition.longitude);
  assert.equal(merged.device_time, freshPosition.device_time);
  assert.equal(merged.position_is_current, true);
  assert.equal(merged.connection_status, 'online');
  assert.equal(merged.last_seen, delayed.last_seen);
});

test('a newer invalid fix preserves the last usable coordinate and marks GPS invalid', () => {
  const invalid = {
    ...freshPosition,
    latitude: null,
    longitude: null,
    has_position: false,
    position_is_current: false,
    gps_fix_status: 'invalid',
    device_time: '2026-12-24T10:01:00Z',
    status: 'unknown',
  };

  const [merged] = mergeLiveMapPositions([freshPosition], [invalid]);

  assert.equal(merged.latitude, freshPosition.latitude);
  assert.equal(merged.longitude, freshPosition.longitude);
  assert.equal(merged.has_position, true);
  assert.equal(merged.position_is_current, false);
  assert.equal(merged.gps_fix_status, 'invalid');
  assert.equal(merged.status, 'unknown');
  assert.equal(merged.device_time, invalid.device_time);
});

test('a newer valid GPS fix advances the marker', () => {
  const newer = {
    ...freshPosition,
    latitude: 36.2,
    longitude: 49.3,
    device_time: '2026-12-24T10:01:00Z',
  };

  const [merged] = mergeLiveMapPositions([freshPosition], [newer]);

  assert.equal(merged.latitude, newer.latitude);
  assert.equal(merged.longitude, newer.longitude);
  assert.equal(merged.device_time, newer.device_time);
});

test('an older response marks the retained fix stale once its age crosses the freshness window', () => {
  const previous = {
    ...freshPosition,
    device_time: '2026-12-24T09:55:00Z',
    fix_age_seconds: 0,
  };
  const older = {
    ...freshPosition,
    device_time: '2026-12-24T09:50:00Z',
    fix_age_seconds: 601,
    gps_fix_status: 'stale',
    position_is_current: false,
    status: 'unknown',
  };

  const [merged] = mergeLiveMapPositions([previous], [older]);

  assert.equal(merged.latitude, previous.latitude);
  assert.equal(merged.position_is_current, false);
  assert.equal(merged.gps_fix_status, 'stale');
  assert.equal(merged.status, 'unknown');
});

test('a delayed response cannot make a newer invalid fix current again', () => {
  const invalid = {
    ...freshPosition,
    latitude: null,
    longitude: null,
    has_position: false,
    position_is_current: false,
    gps_fix_status: 'invalid',
    device_time: '2026-12-24T10:01:00Z',
    fix_age_seconds: 60,
    status: 'unknown',
  };
  const older = {
    ...freshPosition,
    latitude: 36.05,
    longitude: 49.15,
    device_time: '2026-12-24T10:00:30Z',
    fix_age_seconds: 90,
    status: 'moving',
  };

  const [afterInvalid] = mergeLiveMapPositions([freshPosition], [invalid]);
  const [merged] = mergeLiveMapPositions([afterInvalid], [older]);

  assert.equal(merged.latitude, freshPosition.latitude);
  assert.equal(merged.longitude, freshPosition.longitude);
  assert.equal(merged.device_time, invalid.device_time);
  assert.equal(merged.position_is_current, false);
  assert.equal(merged.gps_fix_status, 'invalid');
  assert.equal(merged.status, 'unknown');
  assert.equal(merged.speed, freshPosition.speed);
});

import test from 'node:test';
import assert from 'node:assert/strict';
import { buildUnifiedNotificationPage } from './notificationFeed.js';

const item = (id, category, created_at) => ({ id, category, created_at });

test('unified pagination sorts interleaved feeds before slicing', () => {
  const feeds = {
    business: [
      item('b1', 'management', '2026-12-13T10:00:00Z'),
      item('b2', 'management', '2026-12-13T07:00:00Z'),
    ],
    gps: [
      item('g1', 'gps', '2026-12-13T09:00:00Z'),
      item('g2', 'gps', '2026-12-13T06:00:00Z'),
    ],
    announcements: [
      item('a1', 'announcement', '2026-12-13T08:00:00Z'),
      item('a2', 'announcement', '2026-12-13T05:00:00Z'),
    ],
  };

  assert.deepEqual(
    buildUnifiedNotificationPage({ ...feeds, page: 1, pageSize: 3 }).map((entry) => entry.id),
    ['b1', 'g1', 'a1'],
  );
  assert.deepEqual(
    buildUnifiedNotificationPage({ ...feeds, page: 2, pageSize: 3 }).map((entry) => entry.id),
    ['b2', 'g2', 'a2'],
  );
});

test('category pagination is applied after global merge and filtering', () => {
  const feeds = {
    business: [
      item('b1', 'management', '2026-12-13T10:00:00Z'),
      item('b2', 'management', '2026-12-13T07:00:00Z'),
    ],
    gps: [
      item('g1', 'gps', '2026-12-13T09:00:00Z'),
      item('g2', 'gps', '2026-12-13T06:00:00Z'),
    ],
    announcements: [
      item('a1', 'announcement', '2026-12-13T08:00:00Z'),
    ],
  };

  assert.deepEqual(
    buildUnifiedNotificationPage({ ...feeds, category: 'gps', page: 2, pageSize: 1 }).map((entry) => entry.id),
    ['g2'],
  );
});

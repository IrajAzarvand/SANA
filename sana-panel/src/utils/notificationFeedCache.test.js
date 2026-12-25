import test from 'node:test';
import assert from 'node:assert/strict';

import { updateNotificationFeedResult } from './notificationFeedCache.js';

test('marks matching unread feed items as read and adjusts unread counters', () => {
  const feed = {
    status: 'fulfilled',
    value: {
      results: [
        { id: 'event-1', is_read: false },
        { id: 'event-2', status: 'unread' },
        { id: 'event-3', status: 'read', is_read: true },
      ],
      counts: { unread_total: 2, unread: 2, all_total: 3 },
    },
  };

  const updated = updateNotificationFeedResult(feed, (item) => (
    item.id === 'event-1' || item.id === 'event-2'
      ? { ...item, is_read: true, status: item.status === 'unread' ? 'read' : item.status }
      : item
  ));

  assert.deepEqual(updated.value.results.map((item) => item.is_read), [true, true, true]);
  assert.equal(updated.value.results[1].status, 'read');
  assert.equal(updated.value.counts.unread_total, 0);
  assert.equal(updated.value.counts.unread, 0);
  assert.equal(updated.value.counts.all_total, 3);
});

test('does not decrement unread counters for items already read', () => {
  const feed = {
    status: 'fulfilled',
    value: {
      results: [{ id: 'event-1', is_read: true, status: 'read' }],
      counts: { unread_total: 0 },
    },
  };

  const updated = updateNotificationFeedResult(feed, (item) => ({ ...item, is_read: true }));

  assert.equal(updated.value.counts.unread_total, 0);
});

test('leaves rejected feed results unchanged', () => {
  const feed = { status: 'rejected', reason: new Error('offline') };
  assert.equal(updateNotificationFeedResult(feed, () => ({})), feed);
});

test('resets unread counters after a successful mark-all-read action', () => {
  const feed = {
    status: 'fulfilled',
    value: {
      results: [{ id: 'event-1', is_read: false }],
      counts: { unread_total: 14, unread: 14, all_total: 20 },
    },
  };

  const updated = updateNotificationFeedResult(
    feed,
    (item) => ({ ...item, is_read: true, status: 'read' }),
    { resetUnreadCounts: true },
  );

  assert.equal(updated.value.counts.unread_total, 0);
  assert.equal(updated.value.counts.unread, 0);
  assert.equal(updated.value.counts.all_total, 20);
});


test('adjusts global unread counters when the changed item is outside a cached page', () => {
  const page = {
    status: 'fulfilled',
    value: {
      results: [{ id: 'another-event', is_read: false }],
      counts: { unread_total: 8, unread: 8, all_total: 20 },
    },
  };

  const updated = updateNotificationFeedResult(
    page,
    (item) => item,
    { unreadDelta: 1 },
  );

  assert.equal(updated.value.results[0].is_read, false);
  assert.equal(updated.value.counts.unread_total, 7);
  assert.equal(updated.value.counts.unread, 7);
  assert.equal(updated.value.counts.all_total, 20);
});

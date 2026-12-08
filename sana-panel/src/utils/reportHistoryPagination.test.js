import test from 'node:test';
import assert from 'node:assert/strict';
import { rememberReportHistoryCursor } from './reportHistoryPagination.js';

test('accepts and records a valid history cursor once', () => {
  const seen = new Set();
  const cursor = { cursor_fix_time: '2026-12-08T10:00:00Z', cursor_id: 42 };

  assert.equal(rememberReportHistoryCursor(cursor, seen), true);
  assert.equal(seen.size, 1);
});

test('rejects a repeated history cursor before another page request', () => {
  const seen = new Set();
  const cursor = { cursor_fix_time: '2026-12-08T10:00:00Z', cursor_id: 42 };

  rememberReportHistoryCursor(cursor, seen);
  assert.throws(
    () => rememberReportHistoryCursor(cursor, seen),
    (error) => error.code === 'REPORT_HISTORY_CURSOR_INVALID'
      && /نشانگر صفحه‌بندی تاریخچه تکراری است/.test(error.message),
  );
});

test('rejects malformed cursors instead of continuing pagination', () => {
  assert.throws(
    () => rememberReportHistoryCursor({ cursor_fix_time: '', cursor_id: 42 }, new Set()),
    /نامعتبر است/,
  );
  assert.throws(
    () => rememberReportHistoryCursor({ cursor_fix_time: '2026-12-08T10:00:00Z' }, new Set()),
    /نامعتبر است/,
  );
});

test('treats a missing next cursor as the end of history', () => {
  assert.equal(rememberReportHistoryCursor(null, new Set()), false);
});

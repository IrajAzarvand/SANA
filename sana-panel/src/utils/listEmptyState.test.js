import test from 'node:test';
import assert from 'node:assert/strict';
import { getListEmptyState } from './listEmptyState.js';

test('distinguishes an empty collection from a filtered-out result', () => {
  const empty = getListEmptyState({ entity: 'خودرویی', hasRecords: false, hasFilters: false });
  const filtered = getListEmptyState({ entity: 'خودرویی', hasRecords: true, hasFilters: true });

  assert.match(empty.title, /هنوز/);
  assert.match(filtered.title, /مطابق جستجو یا فیلترها/);
  assert.match(filtered.description, /پاک کنید/);
});

test('explains an empty archived collection separately', () => {
  const state = getListEmptyState({ entity: 'دستگاهی', hasRecords: false, hasFilters: false, archived: true });
  assert.match(state.title, /بایگانی‌شده/);
});

test('supports an entity with records but no active filters', () => {
  const state = getListEmptyState({ entity: 'راننده‌ای', hasRecords: true, hasFilters: false });
  assert.match(state.title, /یافت نشد/);
});

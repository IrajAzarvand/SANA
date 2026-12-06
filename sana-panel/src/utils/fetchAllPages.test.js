import test from 'node:test';
import assert from 'node:assert/strict';
import { fetchAllPages } from './fetchAllPages.js';

globalThis.window = { location: { origin: 'https://sana.example' } };

test('fetches and combines every page while preserving filters', async () => {
  const calls = [];
  const list = async (params) => {
    calls.push(params);
    if (params.page === 1) {
      return {
        results: [{ id: 1 }, { id: 2 }],
        next: 'https://sana.example/api/device-operations/?device=7&page=2',
      };
    }
    return {
      results: [{ id: 3 }],
      next: null,
    };
  };

  const result = await fetchAllPages(list, { device: 7, page_size: 2 });

  assert.deepEqual(result, [{ id: 1 }, { id: 2 }, { id: 3 }]);
  assert.deepEqual(calls, [
    { device: 7, page_size: 2, page: 1 },
    { device: 7, page_size: 2, page: 2 },
  ]);
});

test('returns a non-paginated array response without another request', async () => {
  let calls = 0;
  const result = await fetchAllPages(async () => {
    calls += 1;
    return [{ id: 1 }, { id: 2 }];
  }, { device: 9 });

  assert.deepEqual(result, [{ id: 1 }, { id: 2 }]);
  assert.equal(calls, 1);
});

test('rejects repeated pagination links instead of duplicating history', async () => {
  await assert.rejects(
    fetchAllPages(async () => ({
      results: [{ id: 1 }],
      next: 'https://sana.example/api/device-operations/?page=1',
    })),
    /Pagination loop detected/,
  );
});

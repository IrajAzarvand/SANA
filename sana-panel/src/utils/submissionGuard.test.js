import test from 'node:test';
import assert from 'node:assert/strict';
import { createSubmissionGuard } from './submissionGuard.js';
test('blocks a second invocation while an async action is pending', async () => {
  const guard = createSubmissionGuard(); let resolveAction; let calls = 0;
  const first = guard.run(() => { calls += 1; return new Promise((resolve) => { resolveAction = resolve; }); });
  const second = guard.run(() => { calls += 1; });
  assert.equal(first.accepted, true); assert.equal(second.accepted, false); assert.equal(calls, 1); assert.equal(guard.active, true);
  resolveAction('saved'); assert.equal(await first.value, 'saved'); assert.equal(guard.active, false);
});
test('releases after rejection so the user can retry', async () => {
  const guard = createSubmissionGuard(); const first = guard.run(() => Promise.reject(new Error('network')));
  await assert.rejects(first.value, /network/); assert.equal(guard.active, false);
  const retry = guard.run(() => Promise.resolve('ok')); assert.equal(retry.accepted, true); assert.equal(await retry.value, 'ok');
});
test('releases after a synchronous exception', () => {
  const guard = createSubmissionGuard();
  assert.throws(() => guard.run(() => { throw new Error('invalid'); }), /invalid/); assert.equal(guard.active, false);
});
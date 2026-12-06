import test from 'node:test';
import assert from 'node:assert/strict';
import { getCommands, normalizeCommandText } from './commandPalette.js';

const pathsFor = (role) => getCommands({ role }).map((command) => command.path);

test('command palette exposes only routes available to each customer role', () => {
  const admin = pathsFor('site_admin');
  const mainUser = pathsFor('main_user');
  const branchManager = pathsFor('branch_manager');
  const personalUser = pathsFor('personal_user');

  assert.ok(admin.includes('/panel/reports/live-logs'));
  assert.ok(admin.includes('/panel/subscriptions'));

  assert.ok(mainUser.includes('/panel/subscriptions'));
  assert.ok(mainUser.includes('/panel/branches'));
  assert.ok(mainUser.includes('/panel/users'));
  assert.ok(!mainUser.includes('/panel/reports/live-logs'));

  assert.ok(branchManager.includes('/panel/vehicles'));
  assert.ok(branchManager.includes('/panel/drivers'));
  assert.ok(!branchManager.includes('/panel/subscriptions'));
  assert.ok(!branchManager.includes('/panel/branches'));
  assert.ok(!branchManager.includes('/panel/users'));
  assert.ok(!branchManager.includes('/panel/reports/live-logs'));

  assert.ok(personalUser.includes('/panel/subscriptions'));
  assert.ok(personalUser.includes('/panel/devices'));
  assert.ok(!personalUser.includes('/panel/vehicles'));
  assert.ok(!personalUser.includes('/panel/drivers'));
  assert.ok(!personalUser.includes('/panel/reports/live-logs'));
});

test('all command destinations are unique for every supported role', () => {
  for (const role of ['site_admin', 'main_user', 'branch_manager', 'personal_user']) {
    const paths = pathsFor(role);
    assert.equal(new Set(paths).size, paths.length, `duplicate command path for ${role}`);
  }
});

test('command search normalization handles Persian and Arabic letter variants and diacritics', () => {
  assert.equal(normalizeCommandText('كِتاب ي'), 'کتاب ی');
  assert.equal(normalizeCommandText('  قرارداد  '), 'قرارداد');
});

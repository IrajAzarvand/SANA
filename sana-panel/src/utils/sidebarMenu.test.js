import test from 'node:test';
import assert from 'node:assert/strict';
import { buildSidebarMenu } from './sidebarMenu.js';

function getAllPaths(items) {
  return items.flatMap((item) => [
    item.path,
    ...(item.children || []).map((child) => child.path),
  ].filter(Boolean));
}

function getTopLevelPaths(role) {
  return buildSidebarMenu(role).map((item) => item.path || item.id);
}

test('vehicle navigation is visible to every authorized role while driver navigation stays admin-only', () => {
  const adminPaths = getAllPaths(buildSidebarMenu('site_admin'));
  assert.ok(adminPaths.includes('/panel/vehicles'));
  assert.ok(adminPaths.includes('/panel/drivers'));

  for (const role of ['main_user', 'branch_manager', 'personal_user']) {
    const paths = getAllPaths(buildSidebarMenu(role));
    assert.ok(paths.includes('/panel/vehicles'), `${role} should see vehicles in the sidebar`);
    assert.ok(!paths.includes('/panel/drivers'), `${role} should not see drivers in the sidebar`);
  }
});

test('only site admins see the live logs sidebar entry', () => {
  const adminPaths = getAllPaths(buildSidebarMenu('site_admin'));
  const mainUserPaths = getAllPaths(buildSidebarMenu('main_user'));
  const branchManagerPaths = getAllPaths(buildSidebarMenu('branch_manager'));
  const personalUserPaths = getAllPaths(buildSidebarMenu('personal_user'));

  assert.ok(adminPaths.includes('/panel/reports/live-logs'));
  assert.ok(!mainUserPaths.includes('/panel/reports/live-logs'));
  assert.ok(!branchManagerPaths.includes('/panel/reports/live-logs'));
  assert.ok(!personalUserPaths.includes('/panel/reports/live-logs'));
});

test('organization managers retain their own organization management entries', () => {
  const mainUserPaths = getAllPaths(buildSidebarMenu('main_user'));
  const branchManagerPaths = getAllPaths(buildSidebarMenu('branch_manager'));

  assert.ok(mainUserPaths.includes('/panel/branches'));
  assert.ok(mainUserPaths.includes('/panel/users'));
  assert.ok(!branchManagerPaths.includes('/panel/branches'));
  assert.ok(!branchManagerPaths.includes('/panel/users'));
});

test('personal users only see personal customer navigation', () => {
  const personalPaths = getAllPaths(buildSidebarMenu('personal_user'));

  assert.ok(personalPaths.includes('/panel/devices'));
  assert.ok(personalPaths.includes('/panel/subscriptions'));
  assert.ok(personalPaths.includes('/panel/vehicles'));
  assert.ok(!personalPaths.includes('/panel/drivers'));
  assert.ok(!personalPaths.includes('/panel/branches'));
  assert.ok(!personalPaths.includes('/panel/users'));
});

test('sidebar items are ordered by workflow for every role', () => {
  assert.deepEqual(getTopLevelPaths('site_admin'), [
    '/panel/dashboard', '/panel/map', '/panel/waymorphic-test',
    '/panel/vehicles', '/panel/drivers', '/panel/devices',
    '/panel/companies', '/panel/branches', '/panel/users', '/panel/subscriptions',
    'reports', '/panel/alerts', '/panel/announcements', '/panel/settings',
  ]);
  assert.deepEqual(getTopLevelPaths('main_user'), [
    '/panel/dashboard', '/panel/map',
    '/panel/vehicles', '/panel/devices',
    '/panel/branches', '/panel/users', '/panel/subscriptions',
    'reports', '/panel/alerts', '/panel/settings',
  ]);
  assert.deepEqual(getTopLevelPaths('branch_manager'), [
    '/panel/dashboard', '/panel/map',
    '/panel/vehicles', '/panel/devices',
    'reports', '/panel/alerts', '/panel/settings',
  ]);
  assert.deepEqual(getTopLevelPaths('personal_user'), [
    '/panel/dashboard', '/panel/map',
    '/panel/vehicles', '/panel/devices', '/panel/subscriptions',
    'reports', '/panel/alerts', '/panel/settings',
  ]);
});


test('site announcement management is visible only in the site administrator menu', () => {
  assert.ok(buildSidebarMenu('site_admin').some((item) => item.path === '/panel/announcements'));
  for (const role of ['main_user', 'branch_manager', 'personal_user']) {
    assert.equal(buildSidebarMenu(role).some((item) => item.path === '/panel/announcements'), false);
  }
});

test('unknown and missing roles receive no sidebar entries', () => {
  assert.deepEqual(buildSidebarMenu('unknown_role'), []);
  assert.deepEqual(buildSidebarMenu(undefined), []);
  assert.deepEqual(buildSidebarMenu(null), []);
});

test('unread notification count remains attached to each role menu', () => {
  for (const role of ['site_admin', 'main_user', 'branch_manager', 'personal_user']) {
    const alerts = buildSidebarMenu(role, 17).find((item) => item.path === '/panel/alerts');
    assert.equal(alerts?.badge, 17);
  }
});

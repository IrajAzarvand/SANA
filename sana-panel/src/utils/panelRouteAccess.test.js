import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { canAccessPanelRoute, getAllowedRequestedLocation, isKnownPanelRole, PANEL_ROLES, PANEL_ROUTE_ACCESS } from './panelRouteAccess.js';

const expectedAccess = {
  dashboard: ['site_admin', 'main_user', 'branch_manager', 'personal_user'],
  map: ['site_admin', 'main_user', 'branch_manager', 'personal_user'],
  versatilesTest: ['site_admin'],
  devices: ['site_admin', 'main_user', 'branch_manager', 'personal_user'],
  reports: ['site_admin', 'main_user', 'branch_manager', 'personal_user'],
  tripReports: ['site_admin', 'main_user', 'branch_manager', 'personal_user'],
  liveLogs: ['site_admin'],
  alerts: ['site_admin', 'main_user', 'branch_manager', 'personal_user'],
  announcements: ['site_admin'],
  settings: ['site_admin', 'main_user', 'branch_manager', 'personal_user'],
  vehicles: ['site_admin', 'main_user', 'branch_manager', 'personal_user'],
  drivers: ['site_admin', 'main_user', 'branch_manager'],
  subscriptions: ['site_admin', 'main_user', 'personal_user'],
  subscriptionNew: ['site_admin'],
  subscriptionDetail: ['site_admin', 'main_user', 'personal_user'],
  companies: ['site_admin'],
  users: ['site_admin', 'main_user'],
  branches: ['site_admin', 'main_user'],
};

test('every panel route has an explicit, tested access policy', () => {
  assert.deepEqual(Object.keys(PANEL_ROUTE_ACCESS).sort(), Object.keys(expectedAccess).sort());
});

for (const [routeKey, expectedRoles] of Object.entries(expectedAccess)) {
  test(`route ${routeKey} is accessible only to its intended roles`, () => {
    for (const role of PANEL_ROLES) {
      assert.equal(
        canAccessPanelRoute(role, routeKey),
        expectedRoles.includes(role),
        `${role} access to ${routeKey}`,
      );
    }
    assert.equal(canAccessPanelRoute('unknown_role', routeKey), false);
  });
}

test('unknown route keys fail closed', () => {
  assert.equal(canAccessPanelRoute('site_admin', 'not-a-real-route'), false);
  assert.equal(canAccessPanelRoute('main_user', 'not-a-real-route'), false);
});

test('App applies exactly one tested policy to every panel page route', () => {
  const appSource = readFileSync(new URL('../App.jsx', import.meta.url), 'utf8');
  const routeKeys = [...appSource.matchAll(/routeKey="([^"]+)"/g)].map((match) => match[1]);

  assert.equal(routeKeys.length, Object.keys(PANEL_ROUTE_ACCESS).length);
  assert.deepEqual([...routeKeys].sort(), Object.keys(PANEL_ROUTE_ACCESS).sort());
});


test('only the four supported account roles are recognized', () => {
  for (const role of PANEL_ROLES) assert.equal(isKnownPanelRole(role), true);
  for (const role of ['unknown_role', undefined, null, '', 'SITE_ADMIN']) {
    assert.equal(isKnownPanelRole(role), false);
  }
});


test('allowed login destinations preserve query parameters and hash fragments', () => {
  assert.deepEqual(
    getAllowedRequestedLocation('main_user', {
      pathname: '/panel/reports/trips/',
      search: '?device=352016703005868&from=2026-12-01',
      hash: '#history',
    }),
    {
      pathname: '/panel/reports/trips/',
      search: '?device=352016703005868&from=2026-12-01',
      hash: '#history',
    },
  );
});

test('login destination restoration rejects paths outside the role access policy', () => {
  assert.equal(
    getAllowedRequestedLocation('main_user', {
      pathname: '/panel/reports/live-logs',
      search: '?source=traccar',
      hash: '#latest',
    }),
    null,
  );
});

import test from 'node:test';
import assert from 'node:assert/strict';
import { PANEL_ROUTE_ACCESS, canAccessRole } from '../auth/roleAccess.js';
import { getSidebarMenu } from './navigation.js';

const roles = ['site_admin', 'main_user', 'branch_manager', 'personal_user'];

function menuPaths(role) {
  return getSidebarMenu(role).flatMap((item) => [
    ...(item.path ? [item.path] : []),
    ...(item.children || []).map((child) => child.path),
  ]);
}

test('every protected panel route has an explicit role matrix', () => {
  for (const [path, allowedRoles] of Object.entries(PANEL_ROUTE_ACCESS)) {
    assert.ok(path.startsWith('/panel/'));
    assert.ok(Array.isArray(allowedRoles) && allowedRoles.length > 0);
    for (const role of roles) {
      assert.equal(canAccessRole(role, allowedRoles), role === 'site_admin' || allowedRoles.includes(role),
        `unexpected access for ${role} on ${path}`);
    }
  }
});

test('site admin retains access to every role-restricted route', () => {
  for (const allowedRoles of Object.values(PANEL_ROUTE_ACCESS)) {
    assert.equal(canAccessRole('site_admin', allowedRoles), true);
  }
});

test('company main user does not see the site-admin-only live logs link', () => {
  assert.ok(!menuPaths('main_user').includes('/panel/reports/live-logs'));
  assert.ok(menuPaths('site_admin').includes('/panel/reports/live-logs'));
});

test('sidebar menu paths remain aligned with route access by role', () => {
  const expected = {
    site_admin: ['/panel/companies', '/panel/users', '/panel/branches', '/panel/reports/live-logs'],
    main_user: ['/panel/users', '/panel/branches', '/panel/vehicles', '/panel/drivers'],
    branch_manager: ['/panel/vehicles', '/panel/drivers'],
    personal_user: ['/panel/subscriptions', '/panel/reports/trips'],
  };

  for (const [role, paths] of Object.entries(expected)) {
    const actual = menuPaths(role);
    for (const path of paths) {
      assert.ok(actual.includes(path), `${role} menu should include ${path}`);
    }
  }

  assert.ok(!menuPaths('branch_manager').includes('/panel/users'));
  assert.ok(!menuPaths('personal_user').includes('/panel/vehicles'));
  assert.ok(!menuPaths('personal_user').includes('/panel/drivers'));
});

test('no role receives a sidebar link to a route it cannot access', () => {
  for (const role of roles) {
    for (const path of menuPaths(role)) {
      const allowedRoles = PANEL_ROUTE_ACCESS[path];
      if (allowedRoles) {
        assert.equal(canAccessRole(role, allowedRoles), true,
          `sidebar exposes forbidden route ${path} to ${role}`);
      }
    }
  }
});

test('unrestricted authenticated panel routes remain available to all roles', () => {
  for (const role of roles) {
    assert.equal(canAccessRole(role), true);
    assert.equal(canAccessRole(role, null), true);
  }
});

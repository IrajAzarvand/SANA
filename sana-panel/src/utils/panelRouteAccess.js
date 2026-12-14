export const PANEL_ROUTE_ACCESS = Object.freeze({
  dashboard: null,
  map: null,
  devices: null,
  reports: null,
  tripReports: null,
  liveLogs: ['site_admin'],
  alerts: null,
  announcements: ['site_admin'],
  settings: null,
  vehicles: ['main_user', 'branch_manager', 'personal_user'],
  drivers: ['main_user', 'branch_manager'],
  subscriptions: ['site_admin', 'main_user', 'personal_user'],
  subscriptionNew: ['site_admin'],
  subscriptionDetail: ['site_admin', 'main_user', 'personal_user'],
  companies: ['site_admin'],
  users: ['site_admin', 'main_user'],
  branches: ['site_admin', 'main_user'],
});

export const PANEL_ROLES = Object.freeze([
  'site_admin',
  'main_user',
  'branch_manager',
  'personal_user',
]);

export function isKnownPanelRole(role) {
  return PANEL_ROLES.includes(role);
}

export function canAccessPanelRoute(role, routeKey) {
  if (!isKnownPanelRole(role)) return false;
  if (!Object.hasOwn(PANEL_ROUTE_ACCESS, routeKey)) return false;
  if (role === 'site_admin') return true;
  const allowedRoles = PANEL_ROUTE_ACCESS[routeKey];
  return allowedRoles === null || allowedRoles.includes(role);
}

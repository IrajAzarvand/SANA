export const PANEL_ROUTE_ACCESS = Object.freeze({
  '/panel/vehicles': ['main_user', 'branch_manager'],
  '/panel/drivers': ['main_user', 'branch_manager'],
  '/panel/subscriptions': ['site_admin', 'main_user', 'personal_user'],
  '/panel/subscriptions/new': ['site_admin'],
  '/panel/companies': ['site_admin'],
  '/panel/users': ['site_admin', 'main_user'],
  '/panel/branches': ['site_admin', 'main_user'],
  '/panel/reports/live-logs': ['site_admin'],
});

export function canAccessRole(role, allowedRoles = null) {
  if (!allowedRoles || role === 'site_admin') return true;
  return allowedRoles.includes(role);
}

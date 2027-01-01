export const PANEL_ROUTE_ACCESS = Object.freeze({
  dashboard: null,
  map: null,
  versatilesTest: ['site_admin'],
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


export const PANEL_LANDING_PAGE_OPTIONS = Object.freeze([
  { key: 'dashboard', path: '/panel/dashboard', label: 'داشبورد' },
  { key: 'map', path: '/panel/map', label: 'نقشه زنده' },
  { key: 'devices', path: '/panel/devices', label: 'دستگاه‌ها' },
  { key: 'reports', path: '/panel/reports', label: 'گزارش‌ها' },
  { key: 'tripReports', path: '/panel/reports/trips', label: 'گزارش سفرها' },
  { key: 'liveLogs', path: '/panel/reports/live-logs', label: 'گزارش زنده خام' },
  { key: 'alerts', path: '/panel/alerts', label: 'هشدارها' },
  { key: 'announcements', path: '/panel/announcements', label: 'اعلان‌ها' },
  { key: 'settings', path: '/panel/settings', label: 'تنظیمات' },
  { key: 'vehicles', path: '/panel/vehicles', label: 'خودروها' },
  { key: 'drivers', path: '/panel/drivers', label: 'رانندگان' },
  { key: 'subscriptions', path: '/panel/subscriptions', label: 'قراردادها' },
  { key: 'companies', path: '/panel/companies', label: 'شرکت‌ها' },
  { key: 'users', path: '/panel/users', label: 'کاربران' },
  { key: 'branches', path: '/panel/branches', label: 'شعبه‌ها' },
]);

export function getLandingPageOptions(role) {
  return PANEL_LANDING_PAGE_OPTIONS.filter((option) => canAccessPanelRoute(role, option.key));
}

export function getDefaultLandingPath(user) {
  const page = PANEL_LANDING_PAGE_OPTIONS.find(
    (option) => option.key === user?.default_landing_page,
  );
  return page && canAccessPanelRoute(user?.role, page.key)
    ? page.path
    : '/panel/dashboard';
}

export function canAccessPanelPath(role, pathname) {
  let path = String(pathname || '');
  while (path.length > 1 && path.endsWith('/')) path = path.slice(0, -1);
  const parts = path.split('/').filter(Boolean);
  const isSubscriptionRoute = (
    parts.length === 3 && parts[0] === 'panel' && parts[1] === 'subscriptions'
  );
  const option = PANEL_LANDING_PAGE_OPTIONS.find((item) => item.path === path);
  const routeKey = option?.key || (
    isSubscriptionRoute
      ? (parts[2] === 'new' ? 'subscriptionNew' : 'subscriptionDetail')
      : null
  );
  return Boolean(routeKey && canAccessPanelRoute(role, routeKey));
}

export function getAllowedRequestedLocation(role, requestedLocation) {
  if (!canAccessPanelPath(role, requestedLocation?.pathname)) return null;

  return {
    pathname: requestedLocation.pathname,
    search: requestedLocation.search || '',
    hash: requestedLocation.hash || '',
  };
}

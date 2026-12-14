import {
  LayoutDashboard, Map as MapIcon, Truck, Users, Cpu, BarChart3,
  AlertTriangle, Settings, Building2, Shield, FileText, Megaphone,
} from 'lucide-react';

export function buildSidebarMenu(role, unreadCount = 0) {
  // Keep navigation grouped by workflow: overview, fleet, organization,
  // then reporting and system utilities. Role-specific visibility is unchanged.
  const adminMenu = [
    { path: '/panel/dashboard', icon: LayoutDashboard, label: 'داشبورد' },
    { path: '/panel/map', icon: MapIcon, label: 'نقشه زنده' },

    { path: '/panel/vehicles', icon: Truck, label: 'خودروها' },
    { path: '/panel/drivers', icon: Users, label: 'رانندگان' },
    { path: '/panel/devices', icon: Cpu, label: 'همه دستگاه‌ها' },

    { path: '/panel/companies', icon: Building2, label: 'شرکت‌ها' },
    { path: '/panel/branches', icon: Building2, label: 'شعبه‌ها' },
    { path: '/panel/users', icon: Shield, label: 'کاربران' },
    { path: '/panel/subscriptions', icon: FileText, label: 'قراردادها' },

    {
      id: 'reports',
      icon: BarChart3,
      label: 'گزارش‌ها',
      children: [
        { path: '/panel/reports/trips', label: 'گزارش مسیرها' },
        { path: '/panel/reports/live-logs', label: 'لاگ زنده' },
      ],
    },
    { path: '/panel/alerts', icon: AlertTriangle, label: 'هشدارها', badge: unreadCount },
    { path: '/panel/announcements', icon: Megaphone, label: 'اطلاعیه‌های سایت' },
    { path: '/panel/settings', icon: Settings, label: 'تنظیمات سایت' },
  ];

  const companyMenu = [
    { path: '/panel/dashboard', icon: LayoutDashboard, label: 'داشبورد' },
    { path: '/panel/map', icon: MapIcon, label: 'نقشه زنده' },

    { path: '/panel/vehicles', icon: Truck, label: 'خودروها' },
    { path: '/panel/drivers', icon: Users, label: 'رانندگان' },
    { path: '/panel/devices', icon: Cpu, label: 'دستگاه‌ها' },

    { path: '/panel/branches', icon: Building2, label: 'شعبه‌ها' },
    { path: '/panel/users', icon: Shield, label: 'کاربران' },
    { path: '/panel/subscriptions', icon: FileText, label: 'قرارداد' },

    {
      id: 'reports',
      icon: BarChart3,
      label: 'گزارش‌ها',
      children: [{ path: '/panel/reports/trips', label: 'گزارش مسیرها' }],
    },
    { path: '/panel/alerts', icon: AlertTriangle, label: 'هشدارها', badge: unreadCount },
    { path: '/panel/settings', icon: Settings, label: 'تنظیمات' },
  ];

  const branchManagerMenu = [
    { path: '/panel/dashboard', icon: LayoutDashboard, label: 'داشبورد' },
    { path: '/panel/map', icon: MapIcon, label: 'نقشه زنده' },

    { path: '/panel/vehicles', icon: Truck, label: 'خودروهای شعبه' },
    { path: '/panel/drivers', icon: Users, label: 'رانندگان شعبه' },
    { path: '/panel/devices', icon: Cpu, label: 'دستگاه‌های شعبه' },

    {
      id: 'reports',
      icon: BarChart3,
      label: 'گزارش‌ها',
      children: [{ path: '/panel/reports/trips', label: 'گزارش مسیرها' }],
    },
    { path: '/panel/alerts', icon: AlertTriangle, label: 'هشدارها', badge: unreadCount },
    { path: '/panel/settings', icon: Settings, label: 'تنظیمات' },
  ];

  const personalMenu = [
    { path: '/panel/dashboard', icon: LayoutDashboard, label: 'داشبورد' },
    { path: '/panel/map', icon: MapIcon, label: 'نقشه' },

    { path: '/panel/vehicles', icon: Truck, label: 'خودروهای من' },
    { path: '/panel/devices', icon: Cpu, label: 'دستگاه‌های من' },
    { path: '/panel/subscriptions', icon: FileText, label: 'قرارداد' },

    {
      id: 'reports',
      icon: BarChart3,
      label: 'گزارش‌ها',
      children: [{ path: '/panel/reports/trips', label: 'گزارش مسیرها' }],
    },
    { path: '/panel/alerts', icon: AlertTriangle, label: 'هشدارها', badge: unreadCount },
    { path: '/panel/settings', icon: Settings, label: 'تنظیمات' },
  ];

  if (role === 'site_admin') return adminMenu;
  if (role === 'personal_user') return personalMenu;
  if (role === 'branch_manager') return branchManagerMenu;
  if (role === 'main_user') return companyMenu;
  return [];
}

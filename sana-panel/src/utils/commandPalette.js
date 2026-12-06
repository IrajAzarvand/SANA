export const normalizeCommandText = (value = '') => String(value)
  .toLocaleLowerCase('fa')
  .replace(/[ي]/g, 'ی')
  .replace(/[ك]/g, 'ک')
  .replace(/[\u064B-\u065F\u0670]/g, '')
  .trim();

export function getCommands(user) {
  const role = user?.role;
  const common = [
    { path: '/panel/dashboard', label: 'داشبورد', keywords: 'خانه نمای کلی' },
    { path: '/panel/map', label: 'نقشه زنده', keywords: 'نقشه موقعیت خودرو مکان' },
    { path: '/panel/devices', label: role === 'personal_user' ? 'دستگاه‌های من' : role === 'branch_manager' ? 'دستگاه‌های شعبه' : role === 'main_user' ? 'دستگاه‌های سازمان' : 'همه دستگاه‌ها', keywords: 'gps tracker دستگاه ردیاب سیم کارت imei' },
    { path: '/panel/reports/trips', label: 'گزارش مسیرها', keywords: 'گزارش سفر مسیر تاریخ' },
    { path: '/panel/alerts', label: 'مرکز اعلان‌ها و هشدارها', keywords: 'اعلان نوتیفیکیشن notification رویداد زنگ gps آفلاین آنلاین' },
    { path: '/panel/settings', label: role === 'site_admin' ? 'تنظیمات سایت' : role === 'personal_user' ? 'تنظیمات حساب' : 'تنظیمات سازمان', keywords: 'پروفایل حساب تنظیمات سایت سازمان' },
  ];

  if (role === 'personal_user') {
    return [...common,
      { path: '/panel/subscriptions', label: 'قراردادهای من', keywords: 'قرارداد اشتراک پرداخت' },
      { path: '/panel/reports', label: 'گزارش‌ها', keywords: 'آمار' },
    ];
  }
  if (role === 'site_admin') {
    return [
      ...common,
      { path: '/panel/vehicles', label: 'خودروها', keywords: 'ناوگان' },
      { path: '/panel/drivers', label: 'رانندگان', keywords: 'راننده' },
      { path: '/panel/branches', label: 'شعبه‌ها', keywords: 'شعب' },
      { path: '/panel/users', label: 'کاربران', keywords: 'حساب کاربری' },
      { path: '/panel/companies', label: 'شرکت‌ها', keywords: 'سازمان' },
      { path: '/panel/subscriptions', label: 'قراردادها', keywords: 'اشتراک' },
      { path: '/panel/reports/live-logs', label: 'لاگ زنده سامانه', keywords: 'لاگ ثبت رخداد tcp ترافیک شبکه systemd traccar' },
      { path: '/panel/reports', label: 'گزارش‌ها', keywords: 'آمار' },
    ];
  }
  return [
    ...common,
    { path: '/panel/vehicles', label: 'خودروها', keywords: 'ناوگان' },
    { path: '/panel/drivers', label: 'رانندگان', keywords: 'راننده' },
    { path: '/panel/reports', label: 'گزارش‌ها', keywords: 'آمار' },
    ...(role === 'main_user' ? [
      { path: '/panel/subscriptions', label: 'قراردادهای سازمان', keywords: 'قرارداد اشتراک پرداخت' },
      { path: '/panel/branches', label: 'شعبه‌ها', keywords: 'شعب' },
      { path: '/panel/users', label: 'کاربران سازمان', keywords: 'حساب کاربری اعضا مدیریت کاربران' },
    ] : []),
  ];
}

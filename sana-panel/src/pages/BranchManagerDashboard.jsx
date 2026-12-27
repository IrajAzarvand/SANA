import { Activity, AlertTriangle, ArrowUpLeft, Car, Cpu, Navigation, RefreshCw, Users, WifiOff } from 'lucide-react';
import { Link } from 'react-router-dom';
import PageHeader from '../components/PageHeader';
import Card from '../components/Card';
import GpsFreshness from '../components/GpsFreshness';

const number = (value) => value == null ? '—' : Number(value).toLocaleString('fa-IR');

function Metric({ label, value, icon: Icon, tone }) {
  const tones = {
    brand: 'bg-brand-500/10 text-brand-400',
    info: 'bg-info/10 text-info',
    success: 'bg-success/10 text-success',
    warning: 'bg-warning/10 text-warning',
    muted: 'bg-bg-hover text-text-secondary',
  };

  return (
    <div className="rounded-2xl border border-border-base bg-bg-elevated p-4 sm:p-5">
      <div className="flex items-center justify-between gap-3">
        <span className="text-sm text-text-secondary">{label}</span>
        <span className={`flex h-10 w-10 items-center justify-center rounded-xl ${tones[tone] || tones.brand}`}>
          <Icon size={19} />
        </span>
      </div>
      <div className="mt-3 text-2xl font-bold tabular-nums text-text-primary sm:text-3xl">{number(value)}</div>
    </div>
  );
}

function GpsStatus({ status }) {
  if (!status?.available) {
    return (
      <div className="flex items-start gap-2 rounded-xl border border-warning/25 bg-warning/5 p-4 text-sm leading-7 text-text-secondary">
        <AlertTriangle size={18} className="mt-1 shrink-0 text-warning" />
        <span>اطلاعات زنده GPS در دسترس نیست. وضعیت اتصال دستگاه‌ها در حال حاضر قابل قضاوت نیست.</span>
      </div>
    );
  }

  const total = Number(status.total || 0);
  const online = Number(status.online || 0);
  const offline = Number(status.offline || 0);
  const moving = Number(status.moving || 0);
  const stopped = Number(status.stopped || 0);
  const onlinePercent = total > 0 ? Math.min(100, Math.round((online / total) * 100)) : 0;

  return (
    <div className="space-y-4">
      {total === 0 ? (
        <div className="rounded-xl bg-bg-base px-4 py-6 text-center">
          <Cpu size={24} className="mx-auto text-text-muted" />
          <p className="mt-2 text-sm text-text-secondary">برای این شعبه دستگاه دارای دسترسی معتبر ثبت نشده است.</p>
        </div>
      ) : (
        <>
          <div className="flex items-end justify-between gap-3">
            <div>
              <div className="text-2xl font-bold tabular-nums text-text-primary">{number(online)} <span className="text-xs font-normal text-text-muted">آنلاین</span></div>
              <div className="mt-1 text-xs text-text-muted">از {number(total)} دستگاه دارای دسترسی معتبر</div>
            </div>
            <div className="text-left text-sm font-semibold tabular-nums text-success">{number(onlinePercent)}٪</div>
          </div>
          <div className="h-2.5 overflow-hidden rounded-full bg-bg-hover">
            <div className="h-full rounded-full bg-success transition-all" style={{ width: `${onlinePercent}%` }} />
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            {[
              { label: 'آنلاین', value: online, tone: 'text-success' },
              { label: 'آفلاین', value: offline, tone: 'text-text-secondary' },
              { label: 'در حال حرکت', value: moving, tone: 'text-brand-400' },
              { label: 'متوقف', value: stopped, tone: 'text-warning' },
            ].map((item) => (
              <div key={item.label} className="rounded-xl bg-bg-base p-3 text-center">
                <div className={`text-xl font-bold tabular-nums ${item.tone}`}>{number(item.value)}</div>
                <div className="mt-1 text-[11px] text-text-muted">{item.label}</div>
              </div>
            ))}
          </div>
        </>
      )}
      <p className="text-[11px] leading-5 text-text-muted">
        وضعیت آنلاین بر اساس پاسخ Traccar و دریافت موقعیت در پنج دقیقه اخیر محاسبه می‌شود.
      </p>
      <GpsFreshness status={status} className="text-[11px] leading-5 text-text-muted" />
    </div>
  );
}

export default function BranchManagerDashboard({ stats, user, onRefresh }) {
  const gps = stats?.gps_status;
  const gpsOnline = gps?.available === true ? gps.online : null;
  const fleet = stats?.vehicles_by_status || {};

  return (
    <div className="space-y-6 pb-8">
      <PageHeader
        title={user?.branch_name ? `داشبورد شعبه ${user.branch_name}` : 'داشبورد شعبه'}
        subtitle="نمای عملیاتی خودروها، رانندگان و دستگاه‌های همین شعبه"
        actions={(
          <button type="button" onClick={onRefresh} className="inline-flex items-center gap-2 rounded-xl border border-border-base bg-bg-elevated px-3 py-2 text-xs font-medium text-text-secondary transition-colors hover:bg-bg-hover">
            <RefreshCw size={15} /> به‌روزرسانی اطلاعات
          </button>
        )}
      />

      <section className="relative overflow-hidden rounded-3xl border border-border-base bg-bg-elevated p-5 sm:p-7">
        <div className="pointer-events-none absolute -left-20 -top-24 h-64 w-64 rounded-full bg-brand-500/10 blur-3xl" />
        <div className="relative flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="max-w-2xl">
            <div className="mb-3 inline-flex items-center gap-2 rounded-full border border-brand-500/20 bg-brand-500/10 px-3 py-1.5 text-xs font-medium text-brand-300">
              <Activity size={14} /> مرکز عملیات شعبه
            </div>
            <h2 className="text-xl font-bold leading-9 text-text-primary sm:text-2xl">وضعیت ناوگان شعبه، در یک نگاه</h2>
            <p className="mt-2 text-sm leading-7 text-text-secondary">
              آمار و وضعیت GPS فقط برای خودروها و دستگاه‌هایی نمایش داده می‌شود که در محدوده دسترسی همین شعبه قرار دارند.
            </p>
          </div>
          <div className="rounded-2xl border border-border-base bg-bg-base/80 px-5 py-4">
            <div className="text-xs text-text-muted">دستگاه آنلاین</div>
            <div className={`mt-1 text-3xl font-bold tabular-nums ${gpsOnline == null ? 'text-text-muted' : 'text-success'}`}>{number(gpsOnline)}</div>
            <div className="mt-1 text-[11px] text-text-muted">{gps?.available ? 'وضعیت زنده Traccar' : 'اطلاعات GPS ناموجود'}</div>
          </div>
        </div>
      </section>

      <section className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Metric label="خودروهای شعبه" value={stats?.vehicles} icon={Car} tone="brand" />
        <Metric label="رانندگان شعبه" value={stats?.drivers} icon={Users} tone="info" />
        <Metric label="دستگاه‌های مجاز" value={stats?.devices} icon={Cpu} tone="success" />
        <Metric label="دستگاه‌های آفلاین" value={gps?.available ? gps.offline : null} icon={WifiOff} tone="warning" />
      </section>

      <section className="grid grid-cols-1 gap-4 xl:grid-cols-5">
        <Card title="وضعیت زنده GPS" subtitle="اطلاعات ارتباط و حرکت از Traccar" className="xl:col-span-3">
          <GpsStatus status={gps} />
          <div className="mt-4">
            <Link to="/panel/map" className="inline-flex items-center gap-2 rounded-xl border border-border-base px-3 py-2 text-xs font-medium text-brand-400 hover:bg-bg-hover">
              <Navigation size={15} /> مشاهده نقشه شعبه <ArrowUpLeft size={13} />
            </Link>
          </div>
        </Card>
        <Card title="ترکیب ناوگان" subtitle="بر اساس دسترسی قراردادی معتبر" className="xl:col-span-2">
          <div className="grid grid-cols-2 gap-3">
            <div className="rounded-xl bg-bg-base p-4">
              <div className="text-xs text-text-muted">دارای دستگاه مجاز</div>
              <div className="mt-2 text-2xl font-bold tabular-nums text-success">{number(fleet.with_device)}</div>
            </div>
            <div className="rounded-xl bg-bg-base p-4">
              <div className="text-xs text-text-muted">بدون دستگاه مجاز</div>
              <div className="mt-2 text-2xl font-bold tabular-nums text-text-secondary">{number(fleet.without_device)}</div>
            </div>
          </div>
          <p className="mt-3 text-[11px] leading-5 text-text-muted">
            دستگاه‌های بایگانی‌شده یا فاقد دسترسی معتبر، در این آمار محاسبه نمی‌شوند.
          </p>
        </Card>
      </section>

      <section className="space-y-3">
        <div>
          <h2 className="text-base font-bold text-text-primary">دسترسی سریع</h2>
          <p className="mt-1 text-xs text-text-muted">مدیریت و پیگیری اطلاعات محدوده همین شعبه</p>
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {[
            { to: '/panel/vehicles', label: 'خودروهای شعبه', detail: 'مشاهده و پیگیری خودروها', icon: Car },
            { to: '/panel/drivers', label: 'رانندگان شعبه', detail: 'مشاهده رانندگان و تخصیص‌ها', icon: Users },
            { to: '/panel/devices', label: 'دستگاه‌های شعبه', detail: 'مشاهده دستگاه‌های مجاز', icon: Cpu },
            { to: '/panel/alerts', label: 'هشدارها و رویدادها', detail: 'پیگیری رویدادهای واقعی GPS', icon: AlertTriangle },
          ].map((item) => {
            const Icon = item.icon;
            return (
              <Link key={item.to} to={item.to} className="group flex items-center gap-3 rounded-2xl border border-border-base bg-bg-elevated p-4 transition-colors hover:border-border-strong hover:bg-bg-hover">
                <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-brand-500/10 text-brand-400 theme-icon-surface"><Icon size={20} /></span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-semibold text-text-primary">{item.label}</span>
                  <span className="mt-1 block text-[11px] text-text-muted">{item.detail}</span>
                </span>
                <ArrowUpLeft size={15} className="shrink-0 text-text-muted transition-transform group-hover:-translate-x-1" />
              </Link>
            );
          })}
        </div>
      </section>
    </div>
  );
}

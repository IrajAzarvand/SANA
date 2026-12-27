import { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity, Building2, Car, Cpu, Users, Navigation,
  Search, ArrowUpLeft, RefreshCw, ChevronDown, ChevronUp,
  AlertTriangle, FileText,
} from 'lucide-react';
import PageHeader from '../components/PageHeader';
import Card from '../components/Card';
import Badge from '../components/Badge';
import GpsFreshness from '../components/GpsFreshness';

const number = (value) => value == null ? '—' : Number(value).toLocaleString('fa-IR');
const percent = (part, total) => total > 0 ? Math.round((part / total) * 100) : 0;

function Metric({ label, value, icon: Icon, tone = 'brand', detail }) {
  const tones = {
    brand: 'bg-brand-500/10 text-brand-400',
    info: 'bg-info/10 text-info',
    success: 'bg-success/10 text-success',
    warning: 'bg-warning/10 text-warning',
    muted: 'bg-bg-hover text-text-secondary',
  };
  return (
    <div className="rounded-2xl border border-border-base bg-bg-elevated p-3 sm:p-4">
      <div className="flex items-center justify-between gap-3">
        <span className="text-sm text-text-secondary">{label}</span>
        <span className={`flex h-9 w-9 items-center justify-center rounded-xl ${tones[tone] || tones.brand} theme-icon-surface`}>
          <Icon size={17} />
        </span>
      </div>
      <div className="mt-2 text-xl font-bold tabular-nums text-text-primary sm:text-2xl">{number(value)}</div>
      {detail && <p className="mt-0.5 text-[11px] leading-4 text-text-muted">{detail}</p>}
    </div>
  );
}

function GpsSummary({ status, compact = false }) {
  if (!status?.available) {
    return (
      <div className={`flex items-start gap-2 rounded-xl border border-warning/25 bg-warning/5 p-3 text-xs leading-6 text-text-secondary ${compact ? '' : 'mt-4'}`}>
        <AlertTriangle size={16} className="mt-1 shrink-0 text-warning" />
        <span>اطلاعات زنده GPS در دسترس نیست؛ وضعیت اتصال قابل قضاوت نیست.</span>
      </div>
    );
  }
  const total = Number(status.total || 0);
  const online = Number(status.online || 0);
  const offline = Number(status.offline || 0);
  const moving = Number(status.moving || 0);
  const stopped = Number(status.stopped || 0);
  const onlinePercent = percent(online, total);

  if (total === 0) {
    return (
      <div className={`space-y-3 rounded-xl bg-bg-base p-4 text-xs leading-6 text-text-secondary ${compact ? '' : 'mt-4'}`}>
        <p>برای این شرکت دستگاه دارای دسترسی معتبر جهت دریافت موقعیت ثبت نشده است.</p>
        <GpsFreshness status={status} className="text-[11px] leading-5 text-text-muted" />
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex items-end justify-between gap-3">
        <div>
          <div className="text-xl font-bold tabular-nums text-text-primary">{number(online)} <span className="text-xs font-normal text-text-muted">آنلاین</span></div>
          <div className="mt-1 text-[11px] text-text-muted">از {number(total)} دستگاه دارای دسترسی معتبر</div>
        </div>
        <div className="text-left text-sm font-semibold tabular-nums text-success">{number(onlinePercent)}٪</div>
      </div>
      <div className="h-2.5 overflow-hidden rounded-full bg-bg-hover">
        <div className="h-full rounded-full bg-success transition-all" style={{ width: `${onlinePercent}%` }} />
      </div>
      <div className="grid grid-cols-3 gap-2 text-center">
        <div className="rounded-lg bg-bg-base px-2 py-2">
          <div className="text-sm font-bold tabular-nums text-success">{number(online)}</div>
          <div className="mt-0.5 text-[10px] text-text-muted">آنلاین</div>
        </div>
        <div className="rounded-lg bg-bg-base px-2 py-2">
          <div className="text-sm font-bold tabular-nums text-text-secondary">{number(offline)}</div>
          <div className="mt-0.5 text-[10px] text-text-muted">آفلاین</div>
        </div>
        <div className="rounded-lg bg-bg-base px-2 py-2">
          <div className="text-sm font-bold tabular-nums text-brand-400">{number(moving)}</div>
          <div className="mt-0.5 text-[10px] text-text-muted">در حرکت</div>
        </div>
      </div>
      {!compact && <p className="text-[11px] text-text-muted">متوقف: {number(stopped)} دستگاه آنلاین</p>}
      <GpsFreshness status={status} className="text-[11px] leading-5 text-text-muted" />
    </div>
  );
}

const sortOptions = [
  { value: 'vehicles', label: 'تعداد خودرو' },
  { value: 'drivers', label: 'تعداد راننده' },
  { value: 'devices', label: 'دستگاه مجاز' },
  { value: 'online', label: 'دستگاه آنلاین' },
  { value: 'offline', label: 'دستگاه آفلاین' },
];

export default function CompanyDashboard({ stats, onRefresh }) {
  const [search, setSearch] = useState('');
  const [sortBy, setSortBy] = useState('vehicles');
  const [expandedBranch, setExpandedBranch] = useState(null);

  const branches = Array.isArray(stats?.branch_performance) ? stats.branch_performance : [];
  const gps = stats?.gps_status;
  const query = search.trim().toLocaleLowerCase('fa-IR');
  const filteredBranches = [...branches]
    .filter((branch) => !query || [branch.name, branch.code].some((value) => String(value || '').toLocaleLowerCase('fa-IR').includes(query)))
    .sort((a, b) => {
      const getValue = (branch) => {
        if (sortBy === 'online') return branch.gps_status?.available ? Number(branch.gps_status.online || 0) : -1;
        if (sortBy === 'offline') return branch.gps_status?.available ? Number(branch.gps_status.offline || 0) : -1;
        return Number(branch[sortBy] || 0);
      };
      return getValue(b) - getValue(a) || String(a.name).localeCompare(String(b.name), 'fa');
    });

  return (
    <div className="space-y-6 pb-8">
      <PageHeader
        title="داشبورد سازمان"
        subtitle="نمای یکپارچه ناوگان، دستگاه‌ها و مقایسه عملکرد شعب شرکت"
        actions={
          <button type="button" onClick={onRefresh} className="inline-flex items-center gap-2 rounded-xl border border-border-base bg-bg-elevated px-3 py-2 text-xs font-medium text-text-secondary transition-colors hover:bg-bg-hover">
            <RefreshCw size={15} /> به‌روزرسانی اطلاعات
          </button>
        }
      />

      <section className="relative overflow-hidden rounded-3xl border border-border-base bg-bg-elevated p-5 sm:p-7">
        <div className="pointer-events-none absolute -left-20 -top-24 h-64 w-64 rounded-full bg-brand-500/10 blur-3xl" />
        <div className="relative flex flex-col gap-5 lg:flex-row lg:items-center lg:justify-between">
          <div className="max-w-2xl">
            <div className="mb-3 inline-flex items-center gap-2 rounded-full border border-brand-500/20 bg-brand-500/10 px-3 py-1.5 text-xs font-medium text-brand-300">
              <Building2 size={14} /> مرکز مدیریت ناوگان شرکت
            </div>
            <h2 className="text-lg font-bold leading-8 text-text-primary sm:text-xl">عملکرد تمام شعب، در یک نگاه</h2>
            <p className="mt-2 text-sm leading-7 text-text-secondary">
              شاخص‌های ناوگان و رانندگان را در سطح شرکت ببینید، وضعیت GPS را با تفکیک شعبه مقایسه کنید و برای بررسی جزئیات به فهرست همان بخش بروید.
            </p>
          </div>
          <div className="grid grid-cols-2 gap-3 sm:min-w-72">
            <div className="rounded-2xl border border-border-base bg-bg-base/80 px-4 py-2">
              <div className="text-xs text-text-muted">شعب شرکت</div>
              <div className="mt-0.5 text-2xl font-bold tabular-nums text-text-primary">{number(stats?.branches)}</div>
            </div>
            <div className="rounded-2xl border border-border-base bg-bg-base/80 px-4 py-2">
              <div className="text-xs text-text-muted">کاربران شرکت</div>
              <div className="mt-0.5 text-2xl font-bold tabular-nums text-text-primary">{number(stats?.users)}</div>
            </div>
          </div>
        </div>
      </section>

      <section className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Metric label="خودروهای ثبت‌شده" value={stats?.vehicles} icon={Car} tone="brand" detail="خودروهای بایگانی‌نشده شرکت" />
        <Metric label="رانندگان ثبت‌شده" value={stats?.drivers} icon={Users} tone="info" detail="رانندگان بایگانی‌نشده شرکت" />
        <Metric label="دستگاه‌های مجاز" value={stats?.devices} icon={Cpu} tone="success" detail="بر اساس دسترسی قراردادی معتبر" />
        <Metric label="قرارداد با وضعیت فعال" value={stats?.subscriptions_active} icon={FileText} tone="warning" detail={`بر اساس وضعیت ثبت‌شده؛ ${number(stats?.subscriptions_expiring_soon)} مورد نزدیک به پایان`} />
      </section>

      <section className="grid grid-cols-1 gap-4 xl:grid-cols-5">
        <Card title="وضعیت زنده GPS شرکت" subtitle="اطلاعات ارتباط و حرکت از Traccar" className="xl:col-span-3">
          <GpsSummary status={gps} />
          <div className="mt-4 flex flex-wrap gap-2">
            <Link to="/panel/map" className="inline-flex items-center gap-2 rounded-xl border border-border-base px-3 py-2 text-xs font-medium text-brand-400 hover:bg-bg-hover">
              <Navigation size={15} /> مشاهده نقشه زنده <ArrowUpLeft size={13} />
            </Link>
            <Link to="/panel/devices" className="inline-flex items-center gap-2 rounded-xl border border-border-base px-3 py-2 text-xs font-medium text-text-secondary hover:bg-bg-hover">
              <Cpu size={15} /> فهرست دستگاه‌ها <ArrowUpLeft size={13} />
            </Link>
          </div>
        </Card>
        <Card title="وضعیت قراردادها" subtitle="نمای کلی قراردادهای سازمان" className="xl:col-span-2" headerClassName="px-4 py-3" bodyClassName="p-4">
          <div className="grid grid-cols-2 gap-3">
            <div className="rounded-xl bg-bg-base px-3 py-2.5">
              <div className="text-xs text-text-muted">کل قراردادها</div>
              <div className="mt-1 text-xl font-bold tabular-nums text-text-primary">{number(stats?.subscriptions_total)}</div>
            </div>
            <div className="rounded-xl bg-bg-base px-3 py-2.5">
              <div className="text-xs text-text-muted">دارای وضعیت فعال</div>
              <div className="mt-1 text-xl font-bold tabular-nums text-success">{number(stats?.subscriptions_active)}</div>
            </div>
          </div>
          <div className="mt-2 flex items-center justify-between rounded-xl border border-warning/20 bg-warning/5 px-3 py-2">
            <span className="text-xs text-text-secondary">نزدیک به پایان (۳۰ روز آینده)</span>
            <span className="text-base font-bold tabular-nums text-warning">{number(stats?.subscriptions_expiring_soon)}</span>
          </div>
          <Link to="/panel/subscriptions" className="mt-4 inline-flex items-center gap-2 text-xs font-medium text-brand-400 hover:text-brand-300">
            مشاهده قراردادها <ArrowUpLeft size={14} />
          </Link>
          <p className="mt-2 text-[10px] leading-5 text-text-muted">جزئیات مالی و قراردادها فقط در بخش مجاز قراردادها نمایش داده می‌شود.</p>
        </Card>
      </section>

      <section className="space-y-3">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h2 className="text-base font-bold text-text-primary">مقایسه عملکرد شعب</h2>
            <p className="mt-1 text-xs text-text-muted">شاخص‌ها بر اساس اطلاعات واقعی هر شعبه و دسترسی‌های معتبر محاسبه شده‌اند.</p>
          </div>
          <Link to="/panel/branches" className="inline-flex items-center gap-1 self-start text-xs font-medium text-brand-400 hover:text-brand-300">
            مدیریت شعب <ArrowUpLeft size={14} />
          </Link>
        </div>

        <div className="flex flex-col gap-3 rounded-2xl border border-border-base bg-bg-elevated p-3 sm:flex-row">
          <label className="relative min-w-0 flex-1">
            <Search size={16} className="absolute right-3 top-1/2 -translate-y-1/2 text-text-muted" />
            <input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="جست‌وجوی نام یا کد شعبه" className="w-full rounded-xl border border-border-base bg-bg-base py-2.5 pr-9 pl-3 text-sm text-text-primary outline-none placeholder:text-text-muted focus:border-brand-500" />
          </label>
          <label className="flex items-center gap-2 text-xs text-text-secondary">
            مرتب‌سازی:
            <select value={sortBy} onChange={(event) => setSortBy(event.target.value)} className="rounded-xl border border-border-base bg-bg-base px-3 py-2.5 text-sm text-text-primary outline-none focus:border-brand-500">
              {sortOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
            </select>
          </label>
        </div>

        {branches.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-border-base bg-bg-elevated px-5 py-10 text-center">
            <Building2 size={28} className="mx-auto text-text-muted" />
            <p className="mt-3 text-sm font-semibold text-text-primary">هنوز شعبه‌ای برای این شرکت ثبت نشده است.</p>
            <p className="mt-1 text-xs text-text-muted">پس از ثبت شعبه، شاخص‌های عملکرد آن در این بخش نمایش داده می‌شود.</p>
            <Link to="/panel/branches" className="mt-4 inline-flex text-xs font-medium text-brand-400">ثبت یا مدیریت شعبه‌ها</Link>
          </div>
        ) : filteredBranches.length === 0 ? (
          <div className="rounded-2xl border border-border-base bg-bg-elevated p-8 text-center">
            <p className="text-sm text-text-muted">شعبه‌ای با این نام یا کد پیدا نشد.</p>
            <button type="button" onClick={() => setSearch('')} className="mt-3 rounded-lg border border-border-base px-3 py-2 text-xs font-medium text-brand-400 transition-colors hover:bg-bg-hover">
              پاک کردن جستجو
            </button>
          </div>
        ) : (
          <div className="space-y-3">
            {filteredBranches.map((branch) => {
              const branchGps = branch.gps_status;
              const available = branchGps?.available === true;
              const isExpanded = expandedBranch === branch.id;
              return (
                <article key={branch.id} className="overflow-hidden rounded-2xl border border-border-base bg-bg-elevated">
                  <button type="button" onClick={() => setExpandedBranch(isExpanded ? null : branch.id)} aria-expanded={isExpanded} className="w-full p-3 text-right transition-colors hover:bg-bg-hover sm:p-4">
                    <div className="flex flex-col gap-4 lg:flex-row lg:items-center">
                      <div className="flex min-w-0 flex-1 items-center gap-3">
                        <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-brand-500/10 text-brand-400 theme-icon-surface"><Building2 size={20} /></span>
                        <span className="min-w-0">
                          <span className="flex flex-wrap items-center gap-2">
                            <span className="font-semibold text-text-primary">{branch.name}</span>
                            <span className="font-mono text-[11px] text-text-muted">{branch.code}</span>
                            <Badge variant={branch.status === 'active' ? 'success' : 'neutral'}>{branch.status === 'active' ? 'فعال' : 'غیرفعال'}</Badge>
                          </span>
                          <span className="mt-1 block text-[11px] text-text-muted">برای مشاهده شاخص‌ها و مسیرهای مرتبط انتخاب کنید</span>
                        </span>
                      </div>
                      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:min-w-[520px]">
                        <div className="rounded-lg bg-bg-base px-3 py-1.5"><div className="text-[10px] text-text-muted">خودرو</div><div className="mt-0.5 text-base font-bold tabular-nums text-text-primary">{number(branch.vehicles)}</div></div>
                        <div className="rounded-lg bg-bg-base px-3 py-1.5"><div className="text-[10px] text-text-muted">راننده</div><div className="mt-0.5 text-base font-bold tabular-nums text-text-primary">{number(branch.drivers)}</div></div>
                        <div className="rounded-lg bg-bg-base px-3 py-1.5"><div className="text-[10px] text-text-muted">دستگاه مجاز</div><div className="mt-0.5 text-base font-bold tabular-nums text-text-primary">{number(branch.devices)}</div></div>
                        <div className="rounded-lg bg-bg-base px-3 py-1.5"><div className="text-[10px] text-text-muted">GPS آنلاین</div><div className={`mt-0.5 text-base font-bold tabular-nums ${available ? 'text-success' : 'text-text-muted'}`}>{available ? number(branchGps.online) : '—'}</div></div>
                      </div>
                      <span className="self-end text-text-muted lg:self-center">{isExpanded ? <ChevronUp size={18} /> : <ChevronDown size={18} />}</span>
                    </div>
                  </button>
                  {isExpanded && (
                    <div className="border-t border-border-base bg-bg-base/60 p-3 sm:p-4">
                      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                        <div className="rounded-xl border border-border-base bg-bg-elevated p-3">
                          <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-text-primary"><Activity size={16} className="text-brand-400" /> وضعیت GPS شعبه</div>
                          <GpsSummary status={branchGps} compact />
                        </div>
                        <div className="rounded-xl border border-border-base bg-bg-elevated p-3">
                          <div className="mb-2 text-sm font-semibold text-text-primary">ترکیب ناوگان</div>
                          <div className="grid grid-cols-2 gap-3">
                            <div className="rounded-lg bg-bg-base px-3 py-2"><div className="text-xs text-text-muted">دارای دستگاه مجاز</div><div className="mt-0.5 text-lg font-bold text-success">{number(branch.vehicles_by_status?.with_device)}</div></div>
                            <div className="rounded-lg bg-bg-base px-3 py-2"><div className="text-xs text-text-muted">بدون دستگاه مجاز</div><div className="mt-0.5 text-lg font-bold text-text-secondary">{number(branch.vehicles_by_status?.without_device)}</div></div>
                            <div className="rounded-lg bg-bg-base px-3 py-2"><div className="text-xs text-text-muted">GPS آفلاین</div><div className="mt-0.5 text-lg font-bold text-text-secondary">{available ? number(branchGps.offline) : '—'}</div></div>
                            <div className="rounded-lg bg-bg-base px-3 py-2"><div className="text-xs text-text-muted">در حال حرکت</div><div className="mt-0.5 text-lg font-bold text-brand-400">{available ? number(branchGps.moving) : '—'}</div></div>
                          </div>
                        </div>
                      </div>
                      <div className="mt-4 flex flex-wrap gap-2">
                        <Link to={`/panel/vehicles?branch=${branch.id}`} className="inline-flex items-center gap-2 rounded-xl border border-border-base bg-bg-elevated px-3 py-2 text-xs font-medium text-text-secondary hover:border-brand-500/40 hover:text-brand-400"><Car size={15} /> خودروهای این شعبه <ArrowUpLeft size={13} /></Link>
                        <Link to={`/panel/drivers?branch=${branch.id}`} className="inline-flex items-center gap-2 rounded-xl border border-border-base bg-bg-elevated px-3 py-2 text-xs font-medium text-text-secondary hover:border-brand-500/40 hover:text-brand-400"><Users size={15} /> رانندگان این شعبه <ArrowUpLeft size={13} /></Link>
                        <Link to="/panel/branches" className="inline-flex items-center gap-2 rounded-xl border border-border-base bg-bg-elevated px-3 py-2 text-xs font-medium text-text-secondary hover:border-brand-500/40 hover:text-brand-400">جزئیات مدیریت شعبه <ArrowUpLeft size={13} /></Link>
                      </div>
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}

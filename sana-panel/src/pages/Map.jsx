import { useEffect, useMemo, useState } from 'react';
import {
  CarFront, ChevronDown, MapPin, RefreshCw, Search, X,
} from 'lucide-react';
import apiClient from '../api/client';
import { formatJalaliDateTime } from '../utils/dateUtils';
import { TRACCAR_ATTRIBUTE_LABELS as ATTRIBUTE_LABELS } from '../utils/traccarAttributes';
import LiveDeviceMap from '../../../sana-map/src/LiveDeviceMap';
import { MAP_PROVIDER, MAP_PROVIDERS } from '../../../sana-map/src/config';

const STATUS_META = {
  moving: { label: 'در حرکت', tone: 'text-success', dot: 'bg-success' },
  stopped: { label: 'متوقف', tone: 'text-warning', dot: 'bg-warning' },
  offline: { label: 'آفلاین', tone: 'text-text-muted', dot: 'bg-text-muted' },
  unknown: { label: 'نامشخص', tone: 'text-text-secondary', dot: 'bg-text-secondary' },
};

const STATUS_FILTERS = [
  { value: 'all', label: 'همه' },
  { value: 'online', label: 'آنلاین' },
  { value: 'moving', label: 'در حرکت' },
  { value: 'stopped', label: 'متوقف' },
  { value: 'offline', label: 'آفلاین' },
  { value: 'unknown', label: 'نامشخص' },
];

const COMMON_ATTRIBUTES = [
  'ignition', 'motion', 'sat', 'rssi', 'power',
  'battery', 'fuel', 'odometer', 'hours', 'event',
  'priority', 'gpsStatus', 'hdop', 'pdop',
];

function formatTime(value) {
  return value ? formatJalaliDateTime(value) : 'نامشخص';
}

function formatAttribute(value) {
  if (value === null || value === undefined || value === '') return 'مقدار ارسال نشده';
  if (typeof value === 'boolean') return value ? 'بله / فعال' : 'خیر / غیرفعال';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

function hasCoordinates(position) {
  return position?.has_position === true
    && position?.latitude !== null && position?.latitude !== undefined && position?.latitude !== ''
    && position?.longitude !== null && position?.longitude !== undefined && position?.longitude !== ''
    && Number.isFinite(Number(position.latitude))
    && Number.isFinite(Number(position.longitude))
    && Number(position.latitude) >= -90 && Number(position.latitude) <= 90
    && Number(position.longitude) >= -180 && Number(position.longitude) <= 180;
}

export default function Map() {
  const [positions, setPositions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');
  const [lastUpdated, setLastUpdated] = useState(null);
  const [mapProvider, setMapProvider] = useState(MAP_PROVIDER);
  const [refreshIntervalSeconds, setRefreshIntervalSeconds] = useState(10);
  const [followedDeviceId, setFollowedDeviceId] = useState(null);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('all');
  const [mobileListOpen, setMobileListOpen] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    let active = true;
    apiClient.get('/site-settings/')
      .then(({ data }) => {
        if (!active) return;
        if ([MAP_PROVIDERS.LEAFLET_OSM, MAP_PROVIDERS.NESHAN_LEAFLET].includes(data?.map_provider)) {
          setMapProvider(data.map_provider);
        }
        const interval = Number(data?.map_refresh_interval_seconds);
        if (Number.isInteger(interval) && interval >= 5 && interval <= 300) {
          setRefreshIntervalSeconds(interval);
        }
      })
      .catch(() => {});
    return () => { active = false; };
  }, []);

  useEffect(() => {
    // Neshan road matching is a paid/limited enrichment. An OpenStreetMap
    // viewer must not activate the Neshan polling worker.
    if (mapProvider !== MAP_PROVIDERS.NESHAN_LEAFLET) return undefined;

    const sessionId = window.crypto?.randomUUID
      ? window.crypto.randomUUID()
      : `map-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    const heartbeat = () => {
      apiClient.post('/devices/map-matching-activity/', {
        session_id: sessionId,
        active: true,
      }).catch(() => {});
    };
    heartbeat();
    const timer = window.setInterval(heartbeat, 15000);
    return () => {
      window.clearInterval(timer);
      apiClient.post('/devices/map-matching-activity/', {
        session_id: sessionId,
        active: false,
      }).catch(() => {});
    };
  }, [mapProvider]);

  useEffect(() => {
    let active = true;
    let timer = null;
    let inFlight = false;
    let controller = null;

    const refreshPositions = async () => {
      if (inFlight) return;
      inFlight = true;
      controller = new AbortController();
      setRefreshing(true);
      try {
        const response = await apiClient.get('/devices/map-positions/', {
          signal: controller.signal,
        });
        const data = response.data;
        const items = Array.isArray(data) ? data : Array.isArray(data?.results) ? data.results : [];
        if (active) {
          setPositions(items);
          setLastUpdated(new Date());
          setError('');
        }
      } catch (requestError) {
        if (active) {
          setError(requestError.response?.data?.detail
            || 'دریافت اطلاعات زنده از سرور سانا انجام نشد. اطلاعات قبلی تا برقراری ارتباط حفظ می‌شود.');
        }
      } finally {
        inFlight = false;
        if (active) {
          setLoading(false);
          setRefreshing(false);
          timer = window.setTimeout(refreshPositions, refreshIntervalSeconds * 1000);
        }
      }
    };

    refreshPositions();
    return () => {
      active = false;
      if (timer) window.clearTimeout(timer);
      controller?.abort();
    };
  }, [refreshIntervalSeconds, refreshKey]);

  const counts = useMemo(() => positions.reduce((result, item) => {
    result.total += 1;
    if (Object.prototype.hasOwnProperty.call(result, item.status)) result[item.status] += 1;
    else result.unknown += 1;
    if (hasCoordinates(item)) result.withPosition += 1;
    return result;
  }, { total: 0, moving: 0, stopped: 0, offline: 0, unknown: 0, withPosition: 0 }), [positions]);

  const filteredDevices = useMemo(() => {
    const query = search.trim().toLowerCase();
    return positions.filter((item) => {
      if (statusFilter === 'online' && !['moving', 'stopped'].includes(item.status)) return false;
      if (statusFilter !== 'all' && statusFilter !== 'online' && item.status !== statusFilter) return false;
      if (!query) return true;
      return [item.vehicle_plate, item.imei, item.sim_number]
        .some((value) => String(value || '').toLowerCase().includes(query));
    });
  }, [positions, search, statusFilter]);

  const activeFollowedDeviceId = positions.some(
    (item) => String(item.device_id) === String(followedDeviceId),
  ) ? followedDeviceId : null;

  const selectedDevice = positions.find(
    (item) => String(item.device_id) === String(activeFollowedDeviceId),
  );

  const selectDevice = (id) => {
    setFollowedDeviceId(id);
    setMobileListOpen(false);
  };

  return (
    <div className="flex min-h-0 flex-col gap-3">
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl border border-brand-400/20 bg-brand-500/10 text-brand-400">
            <MapPin size={19} />
          </div>
          <div className="min-w-0">
            <h1 className="text-base font-bold text-text-primary sm:text-lg">مرکز کنترل نقشه زنده</h1>
            <p className="mt-0.5 text-[11px] text-text-muted sm:text-xs">پایش لحظه‌ای ناوگان و وضعیت دستگاه‌های متصل</p>
          </div>
        </div>
        <div data-testid="live-map-top-controls" className="flex w-full min-w-0 flex-wrap items-center justify-end gap-2 sm:w-auto">
          <label className="flex items-center gap-2 rounded-xl border border-border-base bg-bg-elevated px-3 py-2 text-[11px] text-text-secondary">
            <span>نقشه</span>
            <select
              aria-label="انتخاب ارائه‌دهنده نقشه"
              value={mapProvider}
              onChange={(event) => setMapProvider(event.target.value)}
              className="min-w-28 rounded-lg border border-border-base bg-bg-base px-2.5 py-1.5 text-xs text-text-primary outline-none focus:border-brand-400"
            >
              <option value={MAP_PROVIDERS.LEAFLET_OSM}>OpenStreetMap</option>
              <option value={MAP_PROVIDERS.NESHAN_LEAFLET}>نشان</option>
            </select>
          </label>
          <div className="flex flex-wrap items-center gap-2 rounded-xl border border-border-base bg-bg-elevated px-3 py-2 text-[11px] text-text-secondary">
            <span className={`h-2 w-2 rounded-full ${error ? 'bg-danger' : refreshing ? 'bg-warning animate-pulse' : 'bg-success'}`} />
            <span>{error ? 'اختلال ارتباط' : refreshing ? 'در حال بروزرسانی' : 'اتصال برقرار'}</span>
            <span className="border-r border-border-base pr-2 text-text-muted">
              {lastUpdated ? formatTime(lastUpdated.toISOString()) : loading ? 'در انتظار اولین دریافت' : 'زمان دریافت نامشخص'}
            </span>
            <span className="border-r border-border-base pr-2 text-text-muted">هر {refreshIntervalSeconds.toLocaleString('fa-IR')} ثانیه</span>
          </div>
          <button
            type="button"
            onClick={() => setRefreshKey((value) => value + 1)}
            disabled={refreshing}
            title="بروزرسانی موقعیت‌ها"
            aria-label="بروزرسانی موقعیت‌ها"
            className="flex h-10 w-10 items-center justify-center rounded-xl border border-border-base bg-bg-elevated text-text-secondary transition hover:border-brand-400/40 hover:text-brand-400 disabled:opacity-50"
          >
            <RefreshCw size={16} className={refreshing ? 'animate-spin' : ''} />
          </button>
        </div>
      </header>

      {error && (
        <div role="alert" className="shrink-0 rounded-xl border border-warning/30 bg-warning/10 px-3 py-2 text-xs leading-6 text-text-primary">
          {error}
          {positions.length > 0 && <span className="mr-2 text-text-muted">آخرین اطلاعات موفق همچنان نمایش داده می‌شود.</span>}
        </div>
      )}

      <section
        data-testid="live-map-workspace"
        className="relative isolate h-[calc(100dvh-13rem)] min-h-[420px] overflow-hidden rounded-2xl border border-border-base bg-bg-elevated shadow-xl"
      >
        <div className="absolute inset-0">
          <LiveDeviceMap
            positions={filteredDevices}
            provider={mapProvider}
            followPosition={activeFollowedDeviceId || false}
            onSelectDevice={setFollowedDeviceId}
            animationDuration={refreshIntervalSeconds * 1000}
          />
        </div>

        <aside
          data-testid="live-device-panel"
          id="live-device-list"
          className={`absolute right-3 top-3 z-[1001] flex h-[min(72%,560px)] min-h-[220px] w-[min(380px,calc(100%-1.5rem))] flex-col overflow-hidden rounded-2xl border border-white/15 bg-bg-elevated/95 shadow-2xl backdrop-blur-xl transition-transform duration-200 xl:bottom-3 xl:left-auto xl:right-3 xl:top-3 xl:h-auto xl:w-[360px] ${mobileListOpen ? 'translate-x-0 opacity-100' : 'translate-x-[calc(100%+1rem)] opacity-0 pointer-events-none xl:translate-x-0 xl:opacity-100 xl:pointer-events-auto'} `}
        >
          <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border-base px-3 py-3 sm:px-4">
            <div className="min-w-0">
              <div className="text-sm font-bold text-text-primary">دستگاه‌های ناوگان</div>
              <div className="mt-0.5 text-[10px] text-text-muted">انتخاب دستگاه برای مشاهده روی نقشه و دنبال‌کردن مسیر</div>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <span className="rounded-lg bg-brand-500/10 px-2 py-1 text-xs font-bold tabular-nums text-brand-400">{positions.length.toLocaleString('fa-IR')}</span>
              <button type="button" onClick={() => setMobileListOpen(false)} aria-label="بستن فهرست دستگاه‌ها" className="flex h-8 w-8 items-center justify-center rounded-lg text-text-muted transition hover:bg-bg-base hover:text-text-primary xl:hidden">
                <X size={16} />
              </button>
            </div>
          </div>
          <DeviceList
            devices={filteredDevices}
            selectedId={activeFollowedDeviceId}
            search={search}
            setSearch={setSearch}
            statusFilter={statusFilter}
            setStatusFilter={setStatusFilter}
            onSelect={selectDevice}
            total={positions.length}
            loading={loading}
            error={Boolean(error)}
            counts={counts}
          />
        </aside>

        {!mobileListOpen && <button
          type="button"
          onClick={() => setMobileListOpen((value) => !value)}
          aria-expanded={mobileListOpen}
          aria-controls="live-device-list"
          className="absolute right-3 top-3 z-[1002] flex items-center gap-2 rounded-xl border border-white/15 bg-bg-elevated/95 px-3 py-2.5 text-xs font-semibold text-text-primary shadow-xl backdrop-blur-md xl:hidden"
        >
          <CarFront size={16} />
          فهرست دستگاه‌ها
          <span className="rounded-md bg-brand-500/15 px-1.5 py-0.5 text-[10px] text-brand-400">{positions.length.toLocaleString('fa-IR')}</span>
          <Search size={14} />
        </button>}

        {selectedDevice && !mobileListOpen && (
          <div className="absolute bottom-[76px] left-3 z-[1000] w-[min(340px,calc(100%-24px))] sm:bottom-20">
            <DeviceDetails position={selectedDevice} onClose={() => setFollowedDeviceId(null)} />
          </div>
        )}

        {!loading && !error && counts.total === 0 && (
          <div className="pointer-events-none absolute left-1/2 top-1/2 z-[1000] -translate-x-1/2 -translate-y-1/2 rounded-xl border border-border-base bg-bg-elevated/95 px-4 py-3 text-center text-xs text-text-primary shadow-lg backdrop-blur-md">
            <MapPin size={17} className="mx-auto mb-1 text-text-muted" />
            هنوز دستگاهی برای این حساب ثبت نشده است.
          </div>
        )}
        {!loading && !error && counts.total > 0 && counts.withPosition === 0 && (
          <div className="pointer-events-none absolute left-1/2 top-1/2 z-[900] -translate-x-1/2 -translate-y-1/2 rounded-xl border border-border-base bg-bg-elevated/95 px-4 py-3 text-center text-xs text-text-primary shadow-lg backdrop-blur-md">
            <MapPin size={17} className="mx-auto mb-1 text-text-muted" />
            هنوز هیچ‌یک از دستگاه‌ها مختصات قابل‌نمایش ارسال نکرده‌اند.
          </div>
        )}
      </section>
    </div>
  );
}

function groupDevicesByBranch(devices) {
  // Branch metadata is supplied only to company accounts. Keep other roles'
  // existing flat device list unchanged.
  if (!devices.some((device) => device.branch_name)) {
    return [{ branchId: null, branchName: null, devices }];
  }

  const groups = new globalThis.Map();
  devices.forEach((device) => {
    const branchId = device.branch_id == null ? null : String(device.branch_id);
    const key = branchId ?? 'unassigned';
    if (!groups.has(key)) {
      groups.set(key, {
        branchId,
        branchName: device.branch_name || 'بدون شعبه',
        devices: [],
      });
    }
    groups.get(key).devices.push(device);
  });
  return [...groups.values()];
}

function DeviceList({ devices, selectedId, search, setSearch, statusFilter, setStatusFilter, onSelect, total, loading, error, counts }) {
  const [collapsedBranches, setCollapsedBranches] = useState(() => new Set());
  const branchGroups = groupDevicesByBranch(devices);
  const toggleBranch = (branchKey) => {
    setCollapsedBranches((current) => {
      const next = new Set(current);
      if (next.has(branchKey)) next.delete(branchKey);
      else next.add(branchKey);
      return next;
    });
  };
  return (
    <>
      <div className="shrink-0 border-b border-border-base p-3">
        <div className="mb-2 flex items-center justify-between">
          <div className="text-xs font-bold text-text-primary">فهرست دستگاه‌ها</div>
          <span className="text-[10px] text-text-muted">{devices.length.toLocaleString('fa-IR')} از {total.toLocaleString('fa-IR')}</span>
        </div>
        <div className="relative">
          <Search size={14} className="absolute right-3 top-1/2 -translate-y-1/2 text-text-muted" />
          <input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="جست‌وجوی پلاک، IMEI یا سیم‌کارت"
            aria-label="جست‌وجوی دستگاه"
            className="w-full rounded-lg border border-border-base bg-bg-base py-2 pr-8 pl-3 text-xs text-text-primary outline-none placeholder:text-text-muted focus:border-brand-400"
          />
        </div>
        <div data-testid="live-map-status-filters" className="mt-2 flex flex-nowrap gap-1 overflow-x-auto overscroll-x-contain pb-1">
          {STATUS_FILTERS.map((item) => {
            const count = item.value === 'all' ? counts.total
              : item.value === 'online' ? counts.moving + counts.stopped
                : counts[item.value];
            return (
              <button
                type="button"
                key={item.value}
                data-testid={`live-map-status-filter-${item.value}`}
                aria-pressed={statusFilter === item.value}
                onClick={() => setStatusFilter(item.value)}
                className={`inline-flex shrink-0 items-center gap-1.5 rounded-md px-2 py-1.5 text-[10px] font-medium tabular-nums transition ${statusFilter === item.value ? 'bg-brand-500/15 text-brand-400' : 'bg-bg-base text-text-muted hover:text-text-primary'}`}
              >
                <span>{item.label}</span>
                <span data-testid="live-map-status-count" className="font-bold">{Number(count || 0).toLocaleString('fa-IR')}</span>
              </button>
            );
          })}
        </div>
      </div>
      <div data-testid="live-device-scroll-region" className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto overscroll-contain p-2 [scrollbar-gutter:stable]">
        {loading && total === 0 ? (
          <div className="px-3 py-8 text-center text-xs text-text-muted">در حال دریافت فهرست دستگاه‌ها...</div>
        ) : error && total === 0 ? (
          <div role="alert" className="px-3 py-8 text-center text-xs leading-6 text-danger">
            دریافت فهرست دستگاه‌ها ناموفق بود. از دکمهٔ به‌روزرسانی نقشه دوباره تلاش کنید.
          </div>
        ) : devices.length === 0 ? (
          <div className="px-3 py-8 text-center text-xs leading-6 text-text-muted">
            <p>{total === 0 ? 'هنوز دستگاه مجازی برای این حساب ثبت نشده است.' : 'دستگاهی با جستجو یا فیلتر وضعیت فعلی پیدا نشد.'}</p>
            {total > 0 && (search.trim() || statusFilter !== 'all') && (
              <button
                type="button"
                onClick={() => { setSearch(''); setStatusFilter('all'); }}
                className="mt-3 rounded-lg border border-border-base px-3 py-2 text-[11px] font-medium text-brand-400 transition-colors hover:bg-bg-hover"
              >
                پاک کردن جستجو و فیلتر
              </button>
            )}
          </div>
        ) : branchGroups.map((group) => (
          <section
            key={group.branchId ?? 'unassigned'}
            data-testid="live-map-branch-group"
            data-branch-id={group.branchId ?? 'unassigned'}
            className="mb-2 last:mb-0"
          >
            {group.branchName && (() => {
              const branchKey = group.branchId == null ? 'unassigned' : String(group.branchId);
              const collapsed = collapsedBranches.has(branchKey);
              const deviceListId = `live-map-branch-devices-${branchKey}`;
              return (
                <button
                  type="button"
                  data-testid="live-map-branch-toggle"
                  data-branch-id={branchKey}
                  aria-expanded={!collapsed}
                  aria-controls={deviceListId}
                  onClick={() => toggleBranch(branchKey)}
                  className="sticky top-0 z-[1] mb-1 flex w-full items-center justify-between gap-2 rounded-md border border-border-base/70 bg-bg-elevated/95 px-2.5 py-2 text-right backdrop-blur transition hover:border-brand-400/40 hover:bg-bg-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
                >
                  <span className="flex min-w-0 items-center gap-2">
                    <ChevronDown size={14} className={`shrink-0 text-text-muted transition-transform duration-200 ${collapsed ? '-rotate-90' : ''}`} />
                    <span className="truncate text-[11px] font-bold text-text-primary">{group.branchName}</span>
                  </span>
                  <span className="shrink-0 rounded-md bg-bg-base px-1.5 py-0.5 text-[10px] tabular-nums text-text-muted">{group.devices.length.toLocaleString('fa-IR')}</span>
                </button>
              );
            })()}
            <div
              id={group.branchName ? `live-map-branch-devices-${group.branchId == null ? 'unassigned' : String(group.branchId)}` : undefined}
              data-testid="live-map-branch-device-list"
              hidden={group.branchName ? collapsedBranches.has(group.branchId == null ? 'unassigned' : String(group.branchId)) : false}
            >
            {group.devices.map((device) => {
              const meta = STATUS_META[device.status] || STATUS_META.unknown;
              const active = String(selectedId) === String(device.device_id);
              return (
                <button
                  type="button"
                  key={device.device_id}
                  data-testid="live-map-device-row"
                  onClick={() => onSelect(device.device_id)}
                  className={`mb-1.5 flex w-full items-start gap-2 rounded-lg border px-2.5 py-2.5 text-right transition ${active ? 'border-brand-400/50 bg-brand-500/10' : 'border-transparent bg-bg-base/70 hover:border-border-base'}`}
                >
                  <span className={`mt-1 h-2 w-2 shrink-0 rounded-full ${meta.dot}`} />
                  <span className="min-w-0 flex-1">
                    <span data-latin-digits="true" className="block truncate text-xs font-semibold text-text-primary">{device.vehicle_plate || device.imei || `دستگاه ${device.device_id}`}</span>
                    <span data-latin-digits="true" className="mt-1 block truncate text-[10px] text-text-muted" dir="ltr">{device.imei || 'IMEI ثبت نشده'}</span>
                    <span className={`mt-1 block text-[10px] ${meta.tone}`}>{meta.label} · {device.speed == null ? 'سرعت نامشخص' : `${Number(device.speed).toLocaleString('fa-IR')} km/h`}</span>
                    <span className="mt-0.5 block truncate text-[9px] text-text-muted">آخرین دریافت: {formatTime(device.last_seen)}</span>
                  </span>
                </button>
              );
            })}
            </div>
          </section>
        ))}
      </div>
    </>
  );
}

function DeviceDetails({ position, onClose }) {
  const title = position.vehicle_plate || position.imei || `دستگاه ${position.device_id}`;
  const meta = STATUS_META[position.status] || STATUS_META.unknown;
  const attributes = position.attributes && typeof position.attributes === 'object' && !Array.isArray(position.attributes)
    ? position.attributes : {};
  const keys = [...new Set([...COMMON_ATTRIBUTES, ...Object.keys(attributes)])];

  return (
    <div dir="rtl" className="flex max-h-[65vh] flex-col overflow-hidden rounded-xl border border-white/10 bg-bg-elevated/95 shadow-xl backdrop-blur-md">
      <div className="flex items-center justify-between gap-2 border-b border-white/10 px-3 py-2">
        <div className="min-w-0">
          <div data-latin-digits="true" className="truncate text-xs font-bold text-text-primary">{title}</div>
          <div className={`mt-0.5 text-[10px] ${meta.tone}`}>{meta.label}</div>
        </div>
        <button type="button" onClick={onClose} aria-label="بستن جزئیات دستگاه" className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-text-muted hover:bg-bg-base hover:text-text-primary">
          <X size={14} />
        </button>
      </div>
      <div className="grid grid-cols-2 gap-x-4 gap-y-2 px-3 py-2 text-[10px]">
        <Info label="IMEI" value={position.imei || 'نامشخص'} latinDigits />
        <Info label="سرعت" value={position.speed == null ? '—' : `${Number(position.speed).toLocaleString('fa-IR')} km/h`} />
        <Info label="شماره سیم‌کارت" value={position.sim_number || 'ثبت نشده'} latinDigits />
        <Info label="آخرین دریافت Traccar" value={formatTime(position.last_seen)} />
        <Info label="زمان پیام دستگاه" value={formatTime(position.device_time)} />
        <Info label="موقعیت" value={hasCoordinates(position) ? (position.position_is_current ? 'Fix معتبر' : 'آخرین مختصات معتبر') : 'مختصات موجود نیست'} />
        <Info label="تطبیق جاده‌ای" value={position.position_is_matched ? 'انجام شده' : 'انجام نشده'} />
      </div>
      {!position.position_is_current && hasCoordinates(position) && (
        <div className="px-3 pb-2 text-[10px] text-warning">GPS فعلی فاقد Fix معتبر است؛ آخرین مختصات معتبر نمایش داده می‌شود.</div>
      )}
      <details className="border-t border-white/10">
        <summary className="cursor-pointer px-3 py-2 text-[10px] font-semibold text-text-secondary">اطلاعات فنی و Attributeهای Traccar</summary>
        <div className="max-h-[min(32vh,240px)] overflow-y-auto overscroll-contain px-3 pb-2">
          {keys.map((key) => (
            <div key={key} className="flex items-start justify-between gap-3 border-b border-white/5 py-1 text-[10px]">
              <span className="text-text-muted">{ATTRIBUTE_LABELS[key] || key} <span className="opacity-60">({key})</span></span>
              <strong data-latin-digits="true" className="break-all text-left font-medium text-text-primary">{Object.prototype.hasOwnProperty.call(attributes, key) ? formatAttribute(attributes[key]) : 'فاقد اطلاعات'}</strong>
            </div>
          ))}
        </div>
      </details>
    </div>
  );
}

function Info({ label, value, latinDigits = false }) {
  return (
    <div className="min-w-0">
      <div className="text-text-muted">{label}</div>
      <div data-latin-digits={latinDigits ? 'true' : undefined} className="mt-0.5 break-words font-medium text-text-primary">{value}</div>
    </div>
  );
}

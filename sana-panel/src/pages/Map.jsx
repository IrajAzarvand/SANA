import { useEffect, useMemo, useState } from 'react';
import {
  CarFront, ChevronDown, MapPin, Search, X,
} from 'lucide-react';
import apiClient from '../api/client';
import { formatJalaliDateTime } from '../utils/dateUtils';
import { TRACCAR_ATTRIBUTE_LABELS as ATTRIBUTE_LABELS } from '../utils/traccarAttributes';
import LiveDeviceMap from '../../../sana-map/src/LiveDeviceMap';
import { useAuth } from '../context/AuthContext';
import { resolveLiveMapProvider } from '../utils/liveMapProvider';
import { getLiveMapAnimationDuration, mergeLiveMapPositions } from '../utils/liveMapPositions';
import { decodeValhallaPolyline } from '../../../sana-map/src/markerAnimation';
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
  const { isSiteAdmin } = useAuth();
  const [positions, setPositions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');
  const [mapProvider, setMapProvider] = useState(() => resolveLiveMapProvider(MAP_PROVIDER, isSiteAdmin));
  const [refreshIntervalSeconds, setRefreshIntervalSeconds] = useState(10);
  const [followedDeviceId, setFollowedDeviceId] = useState(null);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('all');
  const [mobileListOpen, setMobileListOpen] = useState(false);
  const [routeOverlay, setRouteOverlay] = useState(null);

  const activeFollowedDeviceId = positions.some(
    (item) => String(item.device_id) === String(followedDeviceId),
  ) ? followedDeviceId : null;
  const selectedDevice = positions.find(
    (item) => String(item.device_id) === String(activeFollowedDeviceId),
  );
  const selectedDeviceHasPosition = selectedDevice?.has_position === true;
  const routeSegments = useMemo(() => (
    selectedDeviceHasPosition
    && selectedDevice?.position_is_matched
    && routeOverlay?.deviceId === activeFollowedDeviceId
    && routeOverlay?.deviceTime === selectedDevice?.device_time
    && routeOverlay.segment
      ? [routeOverlay.segment]
      : []
  ), [selectedDeviceHasPosition, selectedDevice?.position_is_matched, selectedDevice?.device_time, routeOverlay, activeFollowedDeviceId]);
  const liveRefreshIntervalSeconds = activeFollowedDeviceId
    ? Math.min(refreshIntervalSeconds, 5)
    : refreshIntervalSeconds;
  useEffect(() => {
    let active = true;
    apiClient.get('/site-settings/')
      .then(({ data }) => {
        if (!active) return;
        if ([MAP_PROVIDERS.LEAFLET_OSM, MAP_PROVIDERS.NESHAN_LEAFLET, MAP_PROVIDERS.OPENFREEMAP_LEAFLET].includes(data?.map_provider)) {
          setMapProvider(resolveLiveMapProvider(data.map_provider, isSiteAdmin));
        }
        const interval = Number(data?.map_refresh_interval_seconds);
        if (Number.isInteger(interval) && interval >= 5 && interval <= 300) {
          setRefreshIntervalSeconds(interval);
        }
      })
      .catch(() => {});
    return () => { active = false; };
  }, [isSiteAdmin]);

  useEffect(() => {
    // Road matching is independent of the selected base-map provider.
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
        const response = await apiClient.get('/devices/map-positions/?playout=1', {
          signal: controller.signal,
        });
        const data = response.data;
        const items = Array.isArray(data) ? data : Array.isArray(data?.results) ? data.results : [];
        if (active) {
          setPositions((previous) => mergeLiveMapPositions(previous, items));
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
          timer = window.setTimeout(refreshPositions, liveRefreshIntervalSeconds * 1000);
        }
      }
    };

    refreshPositions();
    return () => {
      active = false;
      if (timer) window.clearTimeout(timer);
      controller?.abort();
    };
  }, [liveRefreshIntervalSeconds, activeFollowedDeviceId]);

  // Road geometry is an optional visual enrichment. Fetch it independently
  // so a slow Valhalla trace can never delay GPS updates or marker animation.
  useEffect(() => {
    let active = true;
    let timer = null;
    let inFlight = false;
    let controller = null;

    if (!activeFollowedDeviceId || !selectedDeviceHasPosition || !selectedDevice?.position_is_matched || !selectedDevice?.device_time) {
      return () => { active = false; };
    }

    const refreshRoute = async () => {
      if (inFlight) return;
      inFlight = true;
      controller = new AbortController();
      try {
        const response = await apiClient.get(
          `/devices/${activeFollowedDeviceId}/live-map-route/?before=${encodeURIComponent(selectedDevice.device_time)}`,
          { signal: controller.signal },
        );
        if (!active) return;
        const coordinates = decodeValhallaPolyline(response.data?.matched_route_shape);
        if (coordinates.length >= 2) {
          setRouteOverlay({
            deviceId: activeFollowedDeviceId,
            deviceTime: selectedDevice.device_time,
            segment: {
              device_id: activeFollowedDeviceId,
              color: '#0F766E',
              speedBand: 'live',
              coordinates,
            },
          });
        } else {
          setRouteOverlay((current) => (
            current?.deviceId === activeFollowedDeviceId ? null : current
          ));
        }
      } catch (requestError) {
        if (active && requestError.name !== 'CanceledError' && requestError.name !== 'AbortError') {
          // Keep the last usable road overlay during a transient route-service failure.
        }
      } finally {
        inFlight = false;
        if (active) {
          timer = window.setTimeout(refreshRoute, liveRefreshIntervalSeconds * 1000);
        }
      }
    };

    refreshRoute();
    return () => {
      active = false;
      if (timer) window.clearTimeout(timer);
      controller?.abort();
    };
  }, [activeFollowedDeviceId, selectedDeviceHasPosition, selectedDevice?.position_is_matched, selectedDevice?.device_time, liveRefreshIntervalSeconds]);

  const counts = useMemo(() => positions.reduce((result, item) => {
    result.total += 1;
    if (Object.prototype.hasOwnProperty.call(result, item.status)) result[item.status] += 1;
    else result.unknown += 1;
    if (hasCoordinates(item)) result.withPosition += 1;
    if (item.connection_status === 'online') result.online += 1;
    return result;
  }, { total: 0, online: 0, moving: 0, stopped: 0, offline: 0, unknown: 0, withPosition: 0 }), [positions]);

  const filteredDevices = useMemo(() => {
    const query = search.trim().toLowerCase();
    return positions.filter((item) => {
      if (statusFilter === 'online' && item.connection_status !== 'online') return false;
      if (statusFilter !== 'all' && statusFilter !== 'online' && item.status !== statusFilter) return false;
      if (!query) return true;
      return [item.vehicle_plate, item.imei, item.sim_number]
        .some((value) => String(value || '').toLowerCase().includes(query));
    });
  }, [positions, search, statusFilter]);

  const selectDevice = (id) => {
    setFollowedDeviceId(id);
    setMobileListOpen(false);
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-3 px-3 py-2 lg:hidden">
        <div className="flex min-w-0 items-center gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl border border-brand-400/20 bg-brand-500/10 text-brand-400 theme-icon-surface">
            <MapPin size={19} />
          </div>
          <div className="min-w-0">
            <h1 className="text-base font-bold text-text-primary sm:text-lg">مرکز کنترل نقشه زنده</h1>
            <p className="mt-0.5 text-[11px] text-text-muted sm:text-xs">پایش لحظه‌ای ناوگان و وضعیت دستگاه‌های متصل</p>
          </div>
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
        className="relative isolate min-h-[420px] flex-1 overflow-hidden bg-bg-elevated lg:min-h-0"
      >
        <div className="absolute inset-0">
          <LiveDeviceMap
            positions={filteredDevices}
            provider={mapProvider}
            followPosition={activeFollowedDeviceId || false}
            onSelectDevice={setFollowedDeviceId}
            animationDuration={getLiveMapAnimationDuration(liveRefreshIntervalSeconds)}
            routeSegments={routeSegments}
          />
        </div>

        <aside
          data-testid="live-device-panel"
          id="live-device-list"
          className={`absolute right-3 top-3 z-[1001] flex h-[min(72%,560px)] min-h-[220px] w-[min(380px,calc(100%-1.5rem))] flex-col overflow-hidden rounded-2xl border border-border-base bg-bg-elevated shadow-2xl backdrop-blur-xl transition-transform duration-200 lg:bottom-3 lg:left-auto lg:right-3 lg:top-3 lg:h-auto lg:w-[360px] ${mobileListOpen ? 'translate-x-0 opacity-100' : 'translate-x-[calc(100%+1rem)] opacity-0 pointer-events-none lg:translate-x-0 lg:opacity-100 lg:pointer-events-auto'} `}
        >
          <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border-base px-3 py-3 sm:px-4">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <span className="text-sm font-bold text-text-primary">دستگاه‌های ناوگان</span>
                <span
                  data-testid="live-map-connection-indicator"
                  role="status"
                  aria-label={error || loading || refreshing ? 'وضعیت اتصال: در حال اتصال' : 'وضعیت اتصال: متصل'}
                  title={error || loading || refreshing ? 'در حال اتصال' : 'متصل'}
                  className={`h-2.5 w-2.5 shrink-0 rounded-full animate-pulse ${error || loading || refreshing ? 'bg-warning' : 'bg-success'}`}
                />
              </div>
              <div className="mt-0.5 text-[10px] text-text-muted">انتخاب دستگاه برای مشاهده روی نقشه و دنبال‌کردن مسیر</div>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <span className="rounded-lg bg-brand-500/10 px-2 py-1 text-xs font-bold tabular-nums text-brand-400">{positions.length.toLocaleString('fa-IR')}</span>
              <button type="button" onClick={() => setMobileListOpen(false)} aria-label="بستن فهرست دستگاه‌ها" className="flex h-8 w-8 items-center justify-center rounded-lg text-text-muted transition hover:bg-bg-base hover:text-text-primary lg:hidden">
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
          className="absolute right-3 top-3 z-[1002] flex items-center gap-2 rounded-xl border border-border-base bg-bg-elevated px-3 py-2.5 text-xs font-semibold text-text-primary shadow-xl backdrop-blur-md lg:hidden"
        >
          <CarFront size={16} />
          فهرست دستگاه‌ها
          <span className="rounded-md bg-brand-500/15 px-1.5 py-0.5 text-[10px] text-brand-400">{positions.length.toLocaleString('fa-IR')}</span>
          <Search size={14} />
        </button>}

        {selectedDevice && !mobileListOpen && (
          <div data-testid="live-device-details-panel" className="absolute bottom-3 left-3 z-[1000] w-[min(340px,calc(100%-24px))] sm:bottom-20 lg:left-3">
            <DeviceDetails position={selectedDevice} onClose={() => setFollowedDeviceId(null)} />
          </div>
        )}

        {!loading && !error && counts.total === 0 && (
          <div className="pointer-events-none absolute left-1/2 top-1/2 z-[1000] -translate-x-1/2 -translate-y-1/2 rounded-xl border border-border-base bg-bg-elevated px-4 py-3 text-center text-xs text-text-primary shadow-lg backdrop-blur-md">
            <MapPin size={17} className="mx-auto mb-1 text-text-muted" />
            هنوز دستگاهی برای این حساب ثبت نشده است.
          </div>
        )}
        {!loading && !error && counts.total > 0 && counts.withPosition === 0 && (
          <div className="pointer-events-none absolute left-1/2 top-1/2 z-[900] -translate-x-1/2 -translate-y-1/2 rounded-xl border border-border-base bg-bg-elevated px-4 py-3 text-center text-xs text-text-primary shadow-lg backdrop-blur-md">
            <MapPin size={17} className="mx-auto mb-1 text-text-muted" />
            هنوز هیچ‌یک از دستگاه‌ها مختصات قابل‌نمایش ارسال نکرده‌اند.
          </div>
        )}
      </section>
    </div>
  );
}

function groupDevicesByBranch(devices) {
  // Site-admin groups are derived from the selected contract for each device.
  if (devices.some((device) => Object.prototype.hasOwnProperty.call(device, 'customer_type'))) {
    const organizations = new globalThis.Map();
    const personalCustomers = new globalThis.Map();
    const noContract = [];
    const statusLabels = {
      active: 'قرارداد جاری',
      expired: 'قراردادهای منقضی',
      suspended: 'قراردادهای تعلیق‌شده',
      cancelled: 'قراردادهای لغوشده',
      pending: 'قراردادهای در انتظار شروع',
    };

    devices.forEach((device) => {
      if (device.customer_type === 'organization') {
        const customerKey = String(device.organization_id ?? 'unknown');
        const status = device.contract_status || 'unknown';
        const key = `${customerKey}:${status}`;
        if (!organizations.has(key)) {
          organizations.set(key, {
            kind: 'organization', id: customerKey,
            groupKey: key,
            name: device.organization_name || 'شرکت نامشخص',
            statusLabel: statusLabels[status] || 'وضعیت قرارداد نامشخص',
            branches: new globalThis.Map(), count: 0,
          });
        }
        const organization = organizations.get(key);
        const branchKey = device.branch_id == null ? 'unassigned' : String(device.branch_id);
        if (!organization.branches.has(branchKey)) {
          organization.branches.set(branchKey, {
            id: branchKey,
            name: device.branch_id == null ? 'بدون شعبه' : (device.branch_name || 'شعبه نامشخص'),
            devices: [],
          });
        }
        organization.branches.get(branchKey).devices.push(device);
        organization.count += 1;
      } else if (device.customer_type === 'personal') {
        const customerKey = String(device.owner_user_id ?? `unknown-${device.device_id}`);
        const status = device.contract_status || 'unknown';
        const key = `${customerKey}:${status}`;
        if (!personalCustomers.has(key)) {
          personalCustomers.set(key, {
            kind: 'personal', id: customerKey,
            groupKey: key,
            name: device.owner_name || 'مشتری شخصی نامشخص',
            username: device.owner_username || '',
            statusLabel: statusLabels[status] || 'وضعیت قرارداد نامشخص',
            devices: [],
          });
        }
        personalCustomers.get(key).devices.push(device);
      } else {
        noContract.push(device);
      }
    });

    return [
      ...[...organizations.values()]
        .map((organization) => ({
          ...organization,
          branches: [...organization.branches.values()].sort((a, b) => a.name.localeCompare(b.name, 'fa')),
        }))
        .sort((a, b) => a.name.localeCompare(b.name, 'fa') || a.statusLabel.localeCompare(b.statusLabel, 'fa')),
      ...[...personalCustomers.values()]
        .sort((a, b) => a.name.localeCompare(b.name, 'fa') || a.statusLabel.localeCompare(b.statusLabel, 'fa')),
      ...(noContract.length ? [{
        kind: 'unassigned', id: 'no-contract',
        name: 'بدون سابقه قرارداد', statusLabel: 'هیچ سابقه اتصال به قراردادی ثبت نشده',
        devices: noContract,
      }] : []),
    ];
  }

  // Company-facing accounts retain the existing branch-only grouping.
  if (!devices.some((device) => device.branch_name)) {
    return [{ kind: 'branch', branchId: null, branchName: null, devices }];
  }

  const groups = new globalThis.Map();
  devices.forEach((device) => {
    const branchId = device.branch_id == null ? null : String(device.branch_id);
    const key = branchId ?? 'unassigned';
    if (!groups.has(key)) {
      groups.set(key, {
        kind: 'branch',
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
              : item.value === 'online' ? counts.online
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
            دریافت فهرست دستگاه‌ها ناموفق بود. سامانه به‌صورت خودکار برای برقراری مجدد ارتباط تلاش می‌کند.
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
        ) : branchGroups.map((group) => {
          const renderDeviceRows = (groupDevices) => groupDevices.map((device) => {
            const connectionMeta = device.connection_status === 'online'
              ? { label: 'متصل', tone: 'text-success', dot: 'bg-success' }
              : device.connection_status === 'offline'
                ? { label: 'قطع', tone: 'text-text-muted', dot: 'bg-text-muted' }
                : { label: 'نامشخص', tone: 'text-text-secondary', dot: 'bg-text-secondary' };
            const active = String(selectedId) === String(device.device_id);
            return (
              <button
                type="button"
                key={device.device_id}
                data-testid="live-map-device-row"
                onClick={() => onSelect(device.device_id)}
                className={`mb-1.5 flex w-full items-start gap-2 rounded-lg border px-2.5 py-2.5 text-right transition ${active ? 'border-brand-400/50 bg-brand-500/10' : 'border-transparent bg-bg-base hover:border-border-base'}`}
              >
                <span className={`mt-1 h-2 w-2 shrink-0 rounded-full ${connectionMeta.dot}`} />
                <span className="min-w-0 flex-1">
                  <span data-latin-digits="true" className="block truncate text-xs font-semibold text-text-primary">{device.imei || `دستگاه ${device.device_id}`}</span>
                  <span className={`mt-1 block text-[10px] font-medium ${connectionMeta.tone}`}>{connectionMeta.label}</span>
                  <span data-testid="live-map-device-metadata" className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 border-t border-border-base pt-2 text-[10px]">
                    <DeviceListInfo
                      label="شعبه"
                      value={device.branch_id ? (device.branch_name || 'نامشخص') : 'بدون شعبه'}
                    />
                    <DeviceListInfo label="نام راننده" value={device.driver_name || 'تخصیص ندارد'} />
                    <DeviceListInfo label="پلاک خودرو" value={device.vehicle_plate || 'ثبت نشده'} />
                  </span>
                </span>
              </button>
            );
          });

          const toggleGroup = (key) => setCollapsedBranches((current) => {
            const next = new Set(current);
            if (next.has(key)) next.delete(key);
            else next.add(key);
            return next;
          });

          if (group.kind === 'organization') {
            const organizationKey = `organization:${group.groupKey || group.id}`;
            const collapsed = collapsedBranches.has(organizationKey);
            return (
              <section
                key={organizationKey}
                data-testid="live-map-customer-group"
                data-customer-type="organization"
                data-customer-id={group.id}
                className="mb-3 last:mb-0"
              >
                <button
                  type="button"
                  data-testid="live-map-customer-toggle"
                  aria-expanded={!collapsed}
                  onClick={() => toggleGroup(organizationKey)}
                  className="sticky top-0 z-[2] mb-1 flex w-full items-center justify-between gap-2 rounded-lg border border-brand-400/25 bg-brand-500/10 px-3 py-2.5 text-right shadow-sm backdrop-blur transition hover:border-brand-400/50"
                >
                  <span className="flex min-w-0 items-center gap-2">
                    <ChevronDown size={15} className={`shrink-0 text-brand-400 transition-transform ${collapsed ? '-rotate-90' : ''}`} />
                    <span className="min-w-0">
                      <span className="block truncate text-xs font-bold text-text-primary">{group.name}</span>
                      <span className="mt-0.5 block text-[9px] text-text-muted">شرکت · {group.statusLabel}</span>
                    </span>
                  </span>
                  <span className="shrink-0 rounded-md bg-bg-elevated px-2 py-1 text-[10px] font-bold tabular-nums text-brand-400">{group.count.toLocaleString('fa-IR')} دستگاه</span>
                </button>
                {!collapsed && group.branches.map((branch) => {
                  const branchKey = `${organizationKey}:branch:${branch.id}`;
                  const branchCollapsed = collapsedBranches.has(branchKey);
                  const branchDomId = `live-map-devices-${branchKey.replaceAll(':', '-')}`;
                  return (
                    <div key={branchKey} data-testid="live-map-company-branch" data-branch-id={branch.id} className="mr-2 border-r border-border-base pr-2">
                      <button
                        type="button"
                        data-testid="live-map-branch-toggle"
                        data-branch-id={branch.id}
                        aria-expanded={!branchCollapsed}
                        aria-controls={branchDomId}
                        onClick={() => toggleGroup(branchKey)}
                        className="mb-1 flex w-full items-center justify-between gap-2 rounded-md border border-border-base bg-bg-elevated px-2.5 py-2 text-right transition hover:border-brand-400/40 hover:bg-bg-hover"
                      >
                        <span className="flex min-w-0 items-center gap-2">
                          <ChevronDown size={13} className={`shrink-0 text-text-muted transition-transform ${branchCollapsed ? '-rotate-90' : ''}`} />
                          <span className="truncate text-[11px] font-semibold text-text-primary">{branch.name}</span>
                        </span>
                        <span className="rounded-md bg-bg-base px-1.5 py-0.5 text-[10px] tabular-nums text-text-muted">{branch.devices.length.toLocaleString('fa-IR')}</span>
                      </button>
                      <div id={branchDomId} hidden={branchCollapsed}>
                        {renderDeviceRows(branch.devices)}
                      </div>
                    </div>
                  );
                })}
              </section>
            );
          }

          if (group.kind === 'personal' || group.kind === 'unassigned') {
            const groupKey = `${group.kind}:${group.groupKey || group.id}`;
            const collapsed = collapsedBranches.has(groupKey);
            return (
              <section
                key={groupKey}
                data-testid="live-map-customer-group"
                data-customer-type={group.kind}
                data-customer-id={group.id}
                className="mb-3 last:mb-0"
              >
                <button
                  type="button"
                  data-testid="live-map-customer-toggle"
                  aria-expanded={!collapsed}
                  onClick={() => toggleGroup(groupKey)}
                  className="sticky top-0 z-[1] mb-1 flex w-full items-center justify-between gap-2 rounded-lg border border-border-base bg-bg-elevated px-3 py-2.5 text-right backdrop-blur transition hover:border-brand-400/40 hover:bg-bg-hover"
                >
                  <span className="flex min-w-0 items-center gap-2">
                    <ChevronDown size={14} className={`shrink-0 text-text-muted transition-transform ${collapsed ? '-rotate-90' : ''}`} />
                    <span className="min-w-0">
                      <span className="block truncate text-xs font-bold text-text-primary">{group.name}</span>
                      <span className="mt-0.5 block text-[9px] text-text-muted">{group.kind === 'personal' ? `${group.username ? `مشتری شخصی · ${group.username}` : 'مشتری شخصی'} · ${group.statusLabel}` : group.statusLabel}</span>
                    </span>
                  </span>
                  <span className="shrink-0 rounded-md bg-bg-base px-2 py-1 text-[10px] font-bold tabular-nums text-text-muted">{group.devices.length.toLocaleString('fa-IR')} دستگاه</span>
                </button>
                <div hidden={collapsed} className="mr-2 border-r border-border-base pr-2">
                  {renderDeviceRows(group.devices)}
                </div>
              </section>
            );
          }

          const branchKey = group.branchId == null ? 'unassigned' : String(group.branchId);
          const collapsed = collapsedBranches.has(branchKey);
          const deviceListId = `live-map-branch-devices-${branchKey}`;
          return (
            <section
              key={group.branchId ?? 'unassigned'}
              data-testid="live-map-branch-group"
              data-branch-id={group.branchId ?? 'unassigned'}
              className="mb-2 last:mb-0"
            >
              {group.branchName && (
                <button
                  type="button"
                  data-testid="live-map-branch-toggle"
                  data-branch-id={branchKey}
                  aria-expanded={!collapsed}
                  aria-controls={deviceListId}
                  onClick={() => toggleGroup(branchKey)}
                  className="sticky top-0 z-[1] mb-1 flex w-full items-center justify-between gap-2 rounded-md border border-border-base bg-bg-elevated px-2.5 py-2 text-right backdrop-blur transition hover:border-brand-400/40 hover:bg-bg-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
                >
                  <span className="flex min-w-0 items-center gap-2">
                    <ChevronDown size={14} className={`shrink-0 text-text-muted transition-transform duration-200 ${collapsed ? '-rotate-90' : ''}`} />
                    <span className="truncate text-[11px] font-bold text-text-primary">{group.branchName}</span>
                  </span>
                  <span className="shrink-0 rounded-md bg-bg-base px-1.5 py-0.5 text-[10px] tabular-nums text-text-muted">{group.devices.length.toLocaleString('fa-IR')}</span>
                </button>
              )}
              <div id={group.branchName ? deviceListId : undefined} data-testid="live-map-branch-device-list" hidden={group.branchName ? collapsed : false}>
                {renderDeviceRows(group.devices)}
              </div>
            </section>
          );
        })}
      </div>
    </>
  );
}

function DeviceListInfo({ label, value, latinDigits = false }) {
  return (
    <span className="min-w-0">
      <span className="block text-text-muted">{label}</span>
      <span data-latin-digits={latinDigits ? 'true' : undefined} dir={latinDigits ? 'ltr' : undefined} className="mt-0.5 block truncate text-text-primary">{value}</span>
    </span>
  );
}

function DeviceDetails({ position, onClose }) {
  const title = position.vehicle_plate || position.imei || `دستگاه ${position.device_id}`;
  const meta = STATUS_META[position.status] || STATUS_META.unknown;
  const attributes = position.attributes && typeof position.attributes === 'object' && !Array.isArray(position.attributes)
    ? position.attributes : {};
  const keys = [...new Set([...COMMON_ATTRIBUTES, ...Object.keys(attributes)])];

  return (
    <div dir="rtl" className="flex max-h-[65vh] flex-col overflow-hidden rounded-xl border border-border-base bg-bg-elevated shadow-xl backdrop-blur-md">
      <div className="flex items-center justify-between gap-2 border-b border-border-base px-3 py-2">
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
        <Info label={position.position_is_current ? "سرعت" : "آخرین سرعت ثبت‌شده"} value={position.speed == null ? '—' : `${Number(position.speed).toLocaleString('fa-IR')} km/h`} />
        <Info label="شماره سیم‌کارت" value={position.sim_number || 'ثبت نشده'} latinDigits />
        <Info label="اتصال" value={position.connection_status === 'online' ? 'متصل' : position.connection_status === 'offline' ? 'قطع' : 'نامشخص'} />
        <Info label="آخرین دریافت" value={formatTime(position.last_seen)} />
        <Info label="موقعیت" value={hasCoordinates(position) ? (position.gps_fix_status === 'stale' ? 'GPS قدیمی' : position.gps_fix_status === 'invalid' ? 'Fix نامعتبر' : position.position_is_current ? 'Fix تازه' : 'آخرین مختصات') : 'مختصات موجود نیست'} />
        <Info label="دریافت GPS" value={position.gps_update_status === 'waiting' || position.gps_update_status === 'missing' ? 'موقعیت جدیدی دریافت نشده' : position.gps_update_status === 'invalid' ? 'آخرین Fix نامعتبر است' : position.playout_pending ? 'در انتظار آماده‌شدن موقعیت' : position.gps_update_status === 'receiving' ? `دریافت فعال · نمایش با ${position.display_delay_seconds || 12} ثانیه تأخیر` : 'وضعیت نامشخص'} />
        <Info label="تطبیق نقشه‌ای" value={position.position_is_matched ? 'انجام شده' : hasCoordinates(position) ? 'انجام نشده؛ حرکت بر اساس GPS خام' : 'انجام نشده'} />
      </div>
      {(position.gps_update_status === 'waiting' || position.gps_update_status === 'missing') && hasCoordinates(position) && (
        <div className="px-3 pb-2 text-[10px] text-text-secondary">موقعیت جدیدی از دستگاه دریافت نشده است؛ مارکر پس از رسیدن به آخرین موقعیت دریافتی ثابت می‌ماند.</div>
      )}
      {position.playout_pending && (
        <div className="px-3 pb-2 text-[10px] text-warning">موقعیت در حال آماده‌سازی برای نمایش با تأخیر کنترل‌شده است؛ تا آماده‌شدن آن، مختصات جدیدتری جلوتر از زمان نمایش نشان داده نمی‌شود.</div>
      )}
      {!position.position_is_matched && hasCoordinates(position) && (
        <div className="px-3 pb-2 text-[10px] text-text-secondary">تطبیق نقشه‌ای برای این موقعیت انجام نشده؛ مارکر با مختصات خام GPS حرکت می‌کند.</div>
      )}
      {position.gps_update_status === 'invalid' && hasCoordinates(position) && (
        <div className="px-3 pb-2 text-[10px] text-warning">آخرین Fix GPS معتبر نیست؛ مارکر روی آخرین موقعیت معتبر باقی می‌ماند و با مختصات نامعتبر جلو نمی‌رود.</div>
      )}
      {position.gps_fix_status === 'stale' && hasCoordinates(position) && (
        <div className="px-3 pb-2 text-[10px] text-warning">زمان ثبت آخرین Fix قدیمی است؛ مختصات به‌عنوان موقعیت زنده تازه در نظر گرفته نمی‌شود.</div>
      )}
      {position.gps_fix_status === 'invalid' && hasCoordinates(position) && (
        <div className="px-3 pb-2 text-[10px] text-warning">Fix فعلی نامعتبر است؛ آخرین مختصات معتبر نمایش داده می‌شود.</div>
      )}
      <details className="border-t border-border-base">
        <summary className="cursor-pointer px-3 py-2 text-[10px] font-semibold text-text-secondary">اطلاعات فنی</summary>
        <div className="max-h-[min(32vh,240px)] overflow-y-auto overscroll-contain px-3 pb-2">
          {keys.map((key) => (
            <div key={key} className="flex items-start justify-between gap-3 border-b border-border-base py-1 text-[10px]">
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

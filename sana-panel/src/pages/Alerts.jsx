import { useState, useMemo, useEffect, useCallback, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Bell, CheckCheck, CircleAlert, FileText, CarFront, ClipboardList,
  Search, Check, Eye, ArrowUpRight, RefreshCw, Inbox, ChevronLeft, ChevronRight,
} from 'lucide-react';
import PageHeader from '../components/PageHeader';
import { useAuth } from '../context/AuthContext';
import { notificationsAPI } from '../api/services/fleet';
import { formatJalaliDateTime } from '../utils/dateUtils';
import LoadingSpinner from '../components/LoadingSpinner';
import { resolveGpsAlertSeverity } from '../utils/alertSeverity';
import { buildTraccarEventDetails } from '../utils/traccarAttributes';
import { buildUnifiedNotificationPage } from '../utils/notificationFeed';

const ALERTS_PAGE_SIZE = 10;

const eventTypes = {
  commandResult: { label: 'نتیجه اجرای فرمان', severity: 'info', message: 'نتیجه اجرای فرمان دستگاه دریافت شد' },
  deviceOnline: { label: 'اتصال مجدد دستگاه', severity: 'info', message: 'ارتباط دستگاه برقرار شد' },
  deviceUnknown: { label: 'وضعیت ارتباط نامشخص', severity: 'warning', message: 'وضعیت ارتباط دستگاه نامشخص است' },
  deviceOffline: { label: 'قطع ارتباط دستگاه', severity: 'warning', message: 'ارتباط دستگاه قطع شد' },
  deviceInactive: { label: 'عدم فعالیت دستگاه', severity: 'warning', message: 'دستگاه برای مدت طولانی موقعیتی ارسال نکرده است' },
  queuedCommandSent: { label: 'ارسال فرمان در صف', severity: 'info', message: 'فرمان در صف ارسال به دستگاه قرار گرفت' },
  deviceMoving: { label: 'شروع حرکت', severity: 'info', message: 'حرکت خودرو آغاز شد' },
  deviceStopped: { label: 'توقف خودرو', severity: 'info', message: 'خودرو متوقف شد' },
  deviceOverspeed: { label: 'سرعت غیرمجاز', severity: 'critical', message: 'سرعت خودرو از حد مجاز عبور کرد' },
  overspeed: { label: 'سرعت غیرمجاز', severity: 'critical', message: 'هشدار سرعت غیرمجاز ثبت شد' },
  deviceFuelDrop: { label: 'کاهش ناگهانی سوخت', severity: 'warning', message: 'کاهش ناگهانی سطح سوخت تشخیص داده شد' },
  deviceFuelIncrease: { label: 'افزایش ناگهانی سوخت', severity: 'info', message: 'افزایش ناگهانی سطح سوخت تشخیص داده شد' },
  geofenceEnter: { label: 'ورود به محدوده', severity: 'info', message: 'خودرو وارد محدوده جغرافیایی شد' },
  geofenceExit: { label: 'خروج از محدوده', severity: 'warning', message: 'خودرو از محدوده جغرافیایی خارج شد' },
  geofenceCrossed: { label: 'عبور از محدوده', severity: 'warning', message: 'خودرو از مرز محدوده جغرافیایی عبور کرد' },
  proximityEnter: { label: 'ورود به محدوده نزدیکی', severity: 'info', message: 'دستگاه به دستگاه مرتبط نزدیک شد' },
  proximityExit: { label: 'خروج از محدوده نزدیکی', severity: 'warning', message: 'دستگاه از دستگاه مرتبط دور شد' },
  unaccompaniedMotion: { label: 'حرکت بدون همراه', severity: 'warning', message: 'حرکت دستگاه بدون حضور دستگاه همراه تشخیص داده شد' },
  alarm: { label: 'هشدار دستگاه', severity: 'critical', message: 'هشدار توسط خود دستگاه ارسال شد' },
  ignitionOn: { label: 'روشن شدن سوئیچ', severity: 'info', message: 'سوئیچ خودرو روشن شد' },
  ignitionOff: { label: 'خاموش شدن سوئیچ', severity: 'info', message: 'سوئیچ خودرو خاموش شد' },
  driverChanged: { label: 'تغییر راننده', severity: 'info', message: 'راننده دستگاه تغییر کرد' },
  media: { label: 'رسانه جدید', severity: 'info', message: 'رسانه‌ای از دستگاه دریافت شد' },
};

const alarmLabels = {
  general: 'هشدار عمومی', sos: 'دکمه اضطراری', vibration: 'لرزش',
  movement: 'حرکت غیرمجاز', overspeed: 'سرعت غیرمجاز', fallDown: 'سقوط',
  lowPower: 'ولتاژ برق پایین', lowBattery: 'باتری ضعیف', fault: 'خطای دستگاه',
  powerOff: 'خاموشی برق', powerOn: 'وصل شدن برق', door: 'باز شدن در',
  geofence: 'هشدار محدوده جغرافیایی', gpsAntennaCut: 'قطع آنتن GPS',
  accident: 'تصادف', tow: 'یدک‌کش شدن', idle: 'درجا کار کردن موتور',
  fuelLeak: 'نشت سوخت', tampering: 'دست‌کاری دستگاه', removing: 'جدا شدن دستگاه',
};

function presentGpsEvent(alert) {
  const config = eventTypes[alert.type] || {
    label: alert.type ? `رویداد Traccar: ${alert.type}` : 'رویداد ناشناخته',
    severity: 'info',
    message: alert.type ? `رویداد ${alert.type} از Traccar دریافت شد` : 'یک رویداد با نوع نامشخص دریافت شد',
  };
  const attributes = alert.attributes || {};
  const rawAlarm = attributes.alarm;
  const alarms = typeof rawAlarm === 'string'
    ? rawAlarm.split(',').map((value) => value.trim()).filter(Boolean)
    : [];
  const details = [];
  if (attributes.geofence) details.push(`محدوده: ${attributes.geofence}`);
  if (attributes.speed != null) details.push(`سرعت: ${attributes.speed}`);
  if (attributes.speedLimit != null) details.push(`حد مجاز سرعت: ${attributes.speedLimit}`);
  if (attributes.fuel != null) details.push(`سوخت: ${attributes.fuel}`);
  if (attributes.result) details.push(`نتیجه: ${attributes.result}`);
  if (attributes.command) details.push(`فرمان: ${attributes.command}`);
  if (attributes.driverName) details.push(`راننده: ${attributes.driverName}`);
  if (attributes.address) details.push(`موقعیت: ${attributes.address}`);
  const message = alert.type === 'alarm' && alarms.length
    ? `هشدار دستگاه: ${alarms.map((value) => alarmLabels[value] || `هشدار دستگاه (${value})`).join('، ')}`
    : config.message;
  return {
    ...alert,
    notification_key: `gps:${alert.device_id}:${alert.id}`,
    source: 'gps',
    category: 'gps',
    title: config.label,
    message,
    detail: details.join(' • '),
    event_details: buildTraccarEventDetails(alert),
    vehicle: alert.vehicle_plate || 'خودرو بدون پلاک',
    created_at: alert.event_time,
    is_read: alert.status !== 'unread',
    is_resolved: Boolean(alert.is_resolved || alert.resolved_at),
    status: alert.status,
    severity: resolveGpsAlertSeverity(alert, config.severity),
  };
}

function presentBusinessItem(item, personal) {
  return {
    ...item,
    notification_key: `business:${item.id}`,
    source: 'business',
    category: personal ? 'contract' : 'management',
    title: item.title || (personal ? 'اعلان قرارداد و امور مالی' : 'اعلان مدیریتی'),
    message: item.message || '',
    created_at: item.created_at,
    is_read: !!item.is_read,
    severity: 'info',
  };
}

function Metric({ icon: Icon, label, value, tone = 'default' }) {
  const tones = {
    default: 'bg-bg-hover text-text-secondary',
    warning: 'bg-warning/10 text-warning',
    success: 'bg-success/10 text-success',
    brand: 'bg-brand-500/10 text-brand-500',
  };
  return (
    <div className="flex min-w-0 items-center gap-3 rounded-xl border border-border-base bg-bg-elevated px-4 py-3">
      <span className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-lg ${tones[tone]}`}>
        <Icon size={19} />
      </span>
      <div className="min-w-0">
        <div className="text-xl font-bold tabular-nums text-text-primary">{value}</div>
        <div className="truncate text-xs text-text-muted">{label}</div>
      </div>
    </div>
  );
}

function NotificationCard({ item, personal, busy, onRead, onReview, onResolve, onNavigate }) {
  const isGps = item.category === 'gps';
  const tone = item.severity === 'critical'
    ? 'border-r-danger bg-danger/5'
    : item.severity === 'warning'
      ? 'border-r-warning'
      : 'border-r-transparent';
  return (
    <article className={`group rounded-xl border border-border-base border-r-[3px] ${tone} bg-bg-elevated p-4 transition-colors hover:bg-bg-hover/50`}>
      <div className="flex items-start gap-3">
        <div className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-xl ${isGps ? 'bg-info/10 text-info' : item.category === 'contract' ? 'bg-brand-500/10 text-brand-500' : item.category === 'announcement' ? 'bg-brand-500/10 text-brand-500' : 'bg-bg-hover text-text-secondary'}`}>
          {isGps ? <CarFront size={21} /> : item.category === 'contract' ? <FileText size={21} /> : item.category === 'announcement' ? <Bell size={21} /> : <ClipboardList size={21} />}
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold text-text-primary">{item.title}</h3>
            <span className={`rounded-md px-2 py-1 text-[10px] font-medium ${isGps ? 'bg-info/10 text-info' : item.category === 'contract' || item.category === 'announcement' ? 'bg-brand-500/10 text-brand-500' : 'bg-bg-hover text-text-secondary'}`}>
              {isGps ? 'خودرو و GPS' : item.category === 'contract' ? 'قرارداد و مالی' : item.category === 'announcement' ? 'اطلاعیه سایت' : 'مدیریتی'}
            </span>
            {!item.is_read && <span className="h-2 w-2 rounded-full bg-brand-500" title="خوانده‌نشده" />}
          </div>
          <p data-latin-digits="true" className="mt-2 whitespace-pre-line text-sm leading-6 text-text-secondary">{item.message}</p>
          {item.detail && <p data-latin-digits="true" className="mt-1 text-xs leading-5 text-text-muted">{item.detail}</p>}
          {isGps && item.event_details?.length > 0 && (
            <details className="mt-3 rounded-lg border border-border-base bg-bg-hover/40 px-3 py-2">
              <summary className="cursor-pointer text-xs font-medium text-text-secondary">
                جزئیات کامل رویداد Traccar ({item.event_details.length})
              </summary>
              <dl className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
                {item.event_details.map((entry) => (
                  <div key={entry.id} className="min-w-0 rounded-md bg-bg-elevated px-3 py-2">
                    <dt className="text-[11px] text-text-muted">
                      {entry.label} <span dir="ltr" className="font-mono">({entry.key})</span>
                    </dt>
                    <dd data-latin-digits="true" dir="auto" className="mt-1 whitespace-pre-wrap break-words text-xs text-text-primary">{entry.value}</dd>
                  </div>
                ))}
              </dl>
            </details>
          )}
          <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-text-muted">
            {item.vehicle && <span data-latin-digits="true" className="font-medium text-text-secondary">{item.vehicle}</span>}
            {item.vehicle && <span className="text-border-base">•</span>}
            <span>{formatJalaliDateTime(item.created_at || item.event_time) || 'زمان نامشخص'}</span>
            <span className={item.is_read ? 'text-success' : 'text-warning'}>{item.is_read ? 'خوانده‌شده' : 'جدید'}</span>
            {isGps && item.is_resolved && <span className="text-success">رفع‌شده</span>}
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap items-center justify-end gap-1">
          {!item.is_read && (
            <button type="button" onClick={() => onRead(item)} disabled={busy} aria-busy={busy || undefined} title={busy ? "در حال ثبت وضعیت…" : "علامت‌گذاری به‌عنوان خوانده‌شده"} aria-label="خوانده شد" className="rounded-lg p-2 text-text-muted transition-colors hover:bg-brand-500/10 hover:text-brand-500 disabled:opacity-40">
              {busy ? <RefreshCw size={16} className="animate-spin" /> : <Check size={17} />}
            </button>
          )}
          {personal && isGps && item.status === 'unread' && (
            <button type="button" onClick={() => onReview(item)} disabled={busy} aria-busy={busy || undefined} title={busy ? "در حال ثبت وضعیت…" : "بررسی شد"} aria-label="بررسی شد" className="rounded-lg p-2 text-text-muted hover:bg-warning/10 hover:text-warning disabled:opacity-40">{busy ? <RefreshCw size={16} className="animate-spin" /> : <Eye size={16} />}</button>
          )}
          {personal && isGps && !item.is_resolved && ['unread', 'read', 'reviewed'].includes(item.status) && (
            <button type="button" onClick={() => onResolve(item)} disabled={busy} aria-busy={busy || undefined} title={busy ? "در حال ثبت وضعیت…" : "رفع شد"} aria-label="رفع شد" className="rounded-lg p-2 text-text-muted hover:bg-success/10 hover:text-success disabled:opacity-40">{busy ? <RefreshCw size={16} className="animate-spin" /> : <CheckCheck size={16} />}</button>
          )}
          {item.path && (
            <button type="button" onClick={() => onNavigate(item)} title="مشاهده جزئیات" aria-label="مشاهده جزئیات" className="rounded-lg p-2 text-text-muted hover:bg-bg-hover hover:text-text-primary"><ArrowUpRight size={17} /></button>
          )}
        </div>
      </div>
    </article>
  );
}

export default function Alerts() {
  const navigate = useNavigate();
  const { isPersonal, isSiteAdmin, isMainUser } = useAuth();
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');
  const [category, setCategory] = useState('all');
  const [readFilter, setReadFilter] = useState('all');
  const [updating, setUpdating] = useState('');
  const updatingRef = useRef('');
  const [feedCounts, setFeedCounts] = useState({ business: 0, gps: 0, announcements: 0 });
  const [feedTotals, setFeedTotals] = useState({ business: 0, gps: 0, announcements: 0 });
  const feedTotalsRef = useRef(feedTotals);
  const [page, setPage] = useState(1);
  const loadSequenceRef = useRef(0);

  const beginUpdate = (key) => {
    if (updatingRef.current) return false;
    updatingRef.current = key;
    setUpdating(key);
    return true;
  };
  const endUpdate = () => {
    updatingRef.current = '';
    setUpdating('');
  };

  const loadNotifications = useCallback(async () => {
    const requestSequence = ++loadSequenceRef.current;
    const requiredItems = page * ALERTS_PAGE_SIZE;
    const sourcePageSize = 100;
    const sourcePageCount = Math.ceil(requiredItems / sourcePageSize);
    const pageResponses = await Promise.all(
      Array.from({ length: sourcePageCount }, (_, index) => notificationsAPI.listPage({
        page: index + 1,
        page_size: sourcePageSize,
      })),
    );
    if (requestSequence !== loadSequenceRef.current) return;

    const combineFeedPages = (feedIndex) => {
      const feedPages = pageResponses.map((response) => response[feedIndex]);
      if (feedPages.some((result) => result.status === 'rejected')) {
        return { status: 'rejected', reason: new Error('One or more notification pages failed') };
      }
      const firstValue = feedPages[0]?.value || {};
      return {
        status: 'fulfilled',
        value: {
          ...firstValue,
          results: feedPages.flatMap((result) => result.value?.results || []),
        },
      };
    };
    const [businessResult, gpsResult, announcementResult] = [0, 1, 2].map(combineFeedPages);
    if (businessResult.status === 'rejected' && gpsResult.status === 'rejected' && announcementResult.status === 'rejected') {
      throw new Error('notification feeds unavailable');
    }

    const business = businessResult.status === 'fulfilled'
      ? (businessResult.value?.results || []).map((item) => presentBusinessItem(item, isPersonal))
      : null;
    const gps = gpsResult.status === 'fulfilled'
      ? (gpsResult.value?.results || []).map((item) => ({
          ...presentGpsEvent(item),
          is_read: item.status !== 'unread',
          ...(!isPersonal ? { path: '/panel/alerts' } : {}),
        }))
      : null;
    const announcements = announcementResult.status === 'fulfilled'
      ? (announcementResult.value?.results || []).map((item) => ({
          ...item,
          notification_key: `announcement:${item.announcement_id}`,
          source: 'announcement',
          category: 'announcement',
          title: item.title || 'اطلاعیه سایت',
          message: item.body || '',
          detail: item.revision_note
            ? `اصلاحیه: ${item.revision_note}`
            : (item.publisher ? `منتشرکننده: ${item.publisher}` : ''),
          created_at: item.published_at,
          is_read: Boolean(item.is_read),
          severity: 'info',
        }))
      : null;

    setFeedCounts((current) => ({
      business: businessResult.status === 'fulfilled'
        ? Number(businessResult.value?.counts?.unread_total ?? businessResult.value?.counts?.unread ?? (business || []).filter((item) => !item.is_read).length)
        : current.business,
      gps: gpsResult.status === 'fulfilled'
        ? Number(gpsResult.value?.counts?.unread_total ?? gpsResult.value?.counts?.unread ?? (gps || []).filter((item) => item.status === 'unread').length)
        : current.gps,
      announcements: announcementResult.status === 'fulfilled'
        ? Number(announcementResult.value?.counts?.unread_total ?? announcementResult.value?.counts?.unread ?? (announcements || []).filter((item) => !item.is_read).length)
        : current.announcements,
    }));

    const nextFeedTotals = {
      business: businessResult.status === 'fulfilled'
        ? Number(businessResult.value?.pagination?.count ?? businessResult.value?.counts?.all_total ?? businessResult.value?.counts?.all ?? (business || []).length)
        : feedTotalsRef.current.business,
      gps: gpsResult.status === 'fulfilled'
        ? Number(gpsResult.value?.pagination?.count ?? gpsResult.value?.counts?.all ?? (gps || []).length)
        : feedTotalsRef.current.gps,
      announcements: announcementResult.status === 'fulfilled'
        ? Number(announcementResult.value?.pagination?.count ?? announcementResult.value?.counts?.all_total ?? announcementResult.value?.counts?.all ?? (announcements || []).length)
        : feedTotalsRef.current.announcements,
    };
    feedTotalsRef.current = nextFeedTotals;
    setFeedTotals(nextFeedTotals);

    setItems(buildUnifiedNotificationPage({
      business: business || [],
      gps: gps || [],
      announcements: announcements || [],
      category,
      page,
      pageSize: ALERTS_PAGE_SIZE,
    }));

    const visibleTotal = category === 'gps'
      ? nextFeedTotals.gps
      : category === 'announcement'
        ? nextFeedTotals.announcements
        : category === 'all'
          ? nextFeedTotals.business + nextFeedTotals.gps + nextFeedTotals.announcements
          : nextFeedTotals.business;
    const nextPageCount = Math.max(1, Math.ceil(visibleTotal / ALERTS_PAGE_SIZE));
    if (page > nextPageCount) setPage(nextPageCount);

    setError(
      businessResult.status === 'rejected'
      || gpsResult.status === 'rejected'
      || announcementResult.status === 'rejected'
        ? 'بخشی از اعلان‌ها موقتاً در دسترس نیست.'
        : '',
    );
  }, [category, isPersonal, page, setPage]);

  useEffect(() => {
    let active = true;
    let timer = null;
    let running = false;
    const refresh = async () => {
      if (running) return;
      running = true;
      if (document.visibilityState === 'visible') {
        try {
          await loadNotifications();
        } catch {
          if (active) setError('دریافت اعلان‌ها ناموفق بود. دوباره تلاش کنید.');
        }
      }
      running = false;
      if (active) {
        setLoading(false);
        timer = window.setTimeout(refresh, 30000);
      }
    };
    const refreshNow = () => {
      window.clearTimeout(timer);
      refresh();
    };
    refresh();
    window.addEventListener('sana:notifications-updated', refreshNow);
    window.addEventListener('sana:personal-alerts-updated', refreshNow);
    window.addEventListener('sana:panel-notification-state-changed', refreshNow);
    window.addEventListener('sana:traccar-alert-state-changed', refreshNow);
    document.addEventListener('visibilitychange', refreshNow);
    return () => {
      active = false;
      loadSequenceRef.current += 1;
      window.clearTimeout(timer);
      window.removeEventListener('sana:notifications-updated', refreshNow);
      window.removeEventListener('sana:personal-alerts-updated', refreshNow);
      window.removeEventListener('sana:panel-notification-state-changed', refreshNow);
      window.removeEventListener('sana:traccar-alert-state-changed', refreshNow);
      document.removeEventListener('visibilitychange', refreshNow);
    };
  }, [loadNotifications]);

  const unreadCount = feedCounts.business + feedCounts.gps + feedCounts.announcements;
  const totalCount = feedTotals.business + feedTotals.gps + feedTotals.announcements;
  const pageCount = Math.max(1, Math.ceil(
    (category === 'gps'
      ? feedTotals.gps
      : category === 'announcement'
        ? feedTotals.announcements
        : category === 'all'
          ? feedTotals.business + feedTotals.gps + feedTotals.announcements
          : feedTotals.business) / ALERTS_PAGE_SIZE,
  ));
  const gpsCount = feedTotals.gps;

  const businessCount = feedTotals.business;
  const announcementCount = feedTotals.announcements;
  const filtered = useMemo(() => {
    const query = search.trim().toLocaleLowerCase('fa');
    return items.filter((item) => {
      if (category !== 'all' && item.category !== category) return false;
      if (readFilter === 'unread' && item.is_read) return false;
      if (readFilter === 'read' && !item.is_read) return false;
      if (query && ![
        item.title,
        item.message,
        item.detail,
        item.vehicle,
        ...(item.event_details || []).flatMap((entry) => [entry.label, entry.key, entry.value]),
      ].filter(Boolean).some((value) => String(value).toLocaleLowerCase('fa').includes(query))) return false;
      return true;
    });
  }, [items, category, readFilter, search]);

  const markRead = async (item) => {
    if (item.is_read || !beginUpdate(item.notification_key)) return;
    setError('');
    try {
      await notificationsAPI.markRead({
        isGps: item.category === 'gps',
        isAnnouncement: item.category === 'announcement',
        announcementId: item.announcement_id,
        eventKey: item.id,
        deviceId: item.device_id,
        eventId: item.id,
      });
      setItems((current) => current.map((entry) => entry.notification_key === item.notification_key
        ? { ...entry, is_read: true, status: 'read' }
        : entry));
      window.dispatchEvent(new Event('sana:notifications-updated'));
    } catch {
      setError('ثبت وضعیت خواندن اعلان ناموفق بود.');
    } finally {
      endUpdate();
    }
  };

  const updateGpsStatus = async (item, status) => {
    if (!beginUpdate(item.notification_key)) return;
    setError('');
    try {
      await notificationsAPI.updateGpsStatus({ deviceId: item.device_id, eventId: item.id, status });
      setItems((current) => current.map((entry) => {
        if (entry.notification_key !== item.notification_key) return entry;
        if (status === 'resolved') return { ...entry, is_resolved: true };
        return { ...entry, status, is_read: true };
      }));
      window.dispatchEvent(new Event('sana:notifications-updated'));
    } catch {
      setError('ثبت وضعیت هشدار انجام نشد. لطفاً دوباره تلاش کنید.');
    } finally {
      endUpdate();
    }
  };

  const markAllRead = async () => {
    if (!unreadCount || !beginUpdate('all')) return;
    setError('');
    try {
      const [businessResult, gpsResult, announcementResult] = await notificationsAPI.markAllRead();
      setItems((current) => current.map((item) => {
        if (item.category === 'gps' && gpsResult.status === 'fulfilled') {
          return { ...item, is_read: true, status: item.status === 'unread' ? 'read' : item.status };
        }
        if (item.category === 'announcement' && announcementResult?.status === 'fulfilled') {
          return { ...item, is_read: true, status: 'read' };
        }
        if (item.category !== 'gps' && item.category !== 'announcement' && businessResult.status === 'fulfilled') {
          return { ...item, is_read: true, status: item.status === 'unread' ? 'read' : item.status };
        }
        return item;
      }));
      if (businessResult.status === 'rejected' || gpsResult.status === 'rejected' || announcementResult?.status === 'rejected') {
        setError('خواندن همه اعلان‌ها به‌طور کامل انجام نشد.');
      }
      window.dispatchEvent(new Event('sana:notifications-updated'));
    } catch {
      setError('خواندن همه اعلان‌ها ناموفق بود.');
    } finally {
      endUpdate();
    }
  };

  const roleTitle = isSiteAdmin ? 'مرکز اعلان‌های سامانه' : isMainUser ? 'مرکز اعلان‌های سازمان' : 'مرکز اعلان‌ها';
  const categoryTabs = [
    { value: 'all', label: 'همه', count: totalCount },
    { value: 'announcement', label: 'اطلاعیه‌ها', count: announcementCount },
    { value: isPersonal ? 'contract' : 'management', label: isPersonal ? 'قرارداد و مالی' : 'مدیریتی', count: businessCount },
    { value: 'gps', label: 'خودرو و GPS', count: gpsCount },
  ];

  return (
    <div className="space-y-5 pb-8">
      <PageHeader title={roleTitle} subtitle="همه رویدادها و پیام‌های مهم شما، در یک نمای یکپارچه و به‌ترتیب زمان" />

      <section className="overflow-hidden rounded-2xl border border-border-base bg-bg-elevated">
        <div className="flex flex-col justify-between gap-4 border-b border-border-base bg-gradient-to-l from-brand-500/10 via-bg-elevated to-bg-elevated px-5 py-5 sm:flex-row sm:items-center sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-brand-500/10 text-brand-500"><Bell size={24} /></div>
            <div>
              <h2 className="text-base font-bold text-text-primary">صندوق اعلان‌ها</h2>
              <p className="mt-1 text-xs text-text-muted">نمایش یکپارچه، بدون تفکیک صفحه‌ای منابع اعلان</p>
            </div>
          </div>
          {unreadCount > 0 && (
            <button type="button" onClick={markAllRead} disabled={!!updating} aria-busy={updating === 'all' || undefined} className="inline-flex items-center justify-center gap-2 rounded-lg bg-brand-500 px-4 py-2.5 text-xs font-semibold text-white transition-opacity hover:opacity-90 disabled:opacity-50">
              {updating === 'all' ? <><RefreshCw size={15} className="animate-spin" /> در حال خواندن…</> : <><CheckCheck size={15} /> خواندن همه اعلان‌ها</>}
            </button>
          )}
        </div>
        <div className="grid grid-cols-1 gap-3 p-4 sm:grid-cols-3 sm:p-5">
          <Metric icon={Inbox} label="مجموع اعلان‌ها" value={totalCount} tone="brand" />
          <Metric icon={CircleAlert} label="خوانده‌نشده" value={unreadCount} tone="warning" />
          <Metric icon={CheckCheck} label="خوانده‌شده" value={Math.max(0, totalCount - unreadCount)} tone="success" />
        </div>
      </section>

      {error && <div className="rounded-xl border border-danger/30 bg-danger/5 px-4 py-3 text-xs text-danger">{error}</div>}

      <section className="rounded-2xl border border-border-base bg-bg-elevated p-4 sm:p-5">
        <div className="flex flex-col gap-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap gap-1 rounded-xl bg-bg-hover p-1">
              {categoryTabs.map((tab) => (
                <button key={tab.value} type="button" onClick={() => { setCategory(tab.value); setPage(1); }} className={`rounded-lg px-3 py-2 text-xs font-medium transition-colors ${category === tab.value ? 'bg-bg-elevated text-text-primary shadow-sm' : 'text-text-muted hover:text-text-primary'}`}>
                  {tab.label}<span className="mr-1.5 text-[10px] opacity-70">{tab.count}</span>
                </button>
              ))}
            </div>
            <div className="flex items-center gap-1 rounded-lg border border-border-base p-1">
              {[{ value: 'all', label: 'وضعیت: همه' }, { value: 'unread', label: 'جدید' }, { value: 'read', label: 'خوانده‌شده' }].map((tab) => (
                <button key={tab.value} type="button" onClick={() => { setReadFilter(tab.value); setPage(1); }} className={`rounded-md px-2.5 py-1.5 text-[11px] transition-colors ${readFilter === tab.value ? 'bg-brand-500/10 text-brand-500' : 'text-text-muted hover:text-text-primary'}`}>{tab.label}</button>
              ))}
            </div>
          </div>
          <div className="relative">
            <Search size={17} className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-text-muted" />
            <input value={search} onChange={(event) => { setSearch(event.target.value); setPage(1); }} placeholder="جستجو در اعلان‌های صفحه جاری..." className="w-full rounded-xl border border-border-base bg-bg-base py-3 pr-10 pl-4 text-sm text-text-primary outline-none transition-colors placeholder:text-text-muted focus:border-brand-500" />
          </div>
        </div>
      </section>

      <div className="flex items-center justify-between gap-3 px-1">
        <div>
          <h2 className="text-sm font-bold text-text-primary">فهرست اعلان‌ها</h2>
          <p className="mt-1 text-[11px] text-text-muted">نمایش {filtered.length} مورد از {items.length} اعلان این صفحه · مجموع {totalCount} اعلان</p>
        </div>
        <span className="text-[11px] text-text-muted">مرتب‌سازی: جدیدترین</span>
      </div>

      {loading ? (
        <div className="flex justify-center rounded-2xl border border-border-base bg-bg-elevated py-14"><LoadingSpinner /></div>
      ) : filtered.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-border-base bg-bg-elevated px-5 py-14 text-center">
          <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-bg-hover text-text-muted"><Bell size={25} /></div>
          <h3 className="mt-4 text-sm font-semibold text-text-primary">{items.length ? 'در این صفحه اعلانی مطابق فیلترها پیدا نشد' : totalCount ? 'در این صفحه اعلانی وجود ندارد' : 'صندوق اعلان‌ها خالی است'}</h3>
          <p className="mx-auto mt-2 max-w-md text-xs leading-6 text-text-muted">{items.length ? 'فیلترها را تغییر دهید یا صفحه دیگری را بررسی کنید.' : totalCount ? `در مجموع ${totalCount} اعلان در سوابق ثبت شده است؛ برای مرور سوابق از صفحه‌بندی استفاده کنید.` : 'به‌محض ثبت رویداد جدید در سامانه، قرارداد یا دستگاه‌های شما، اعلان آن در اینجا نمایش داده می‌شود.'}</p>
          {items.length > 0 && (
            <button type="button" onClick={() => { setCategory('all'); setReadFilter('all'); setSearch(''); setPage(1); }} className="mt-4 rounded-lg border border-border-base px-3 py-2 text-xs font-medium text-brand-400 transition-colors hover:bg-bg-hover">
              پاک کردن فیلترها و جستجو
            </button>
          )}
        </div>
      ) : (
        <div className="space-y-3">
          {filtered.map((item) => (
            <NotificationCard
              key={item.notification_key}
              item={item}
              personal={isPersonal}
              busy={updating === item.notification_key || updating === 'all'}
              onRead={markRead}
              onReview={(entry) => updateGpsStatus(entry, 'reviewed')}
              onResolve={(entry) => updateGpsStatus(entry, 'resolved')}
              onNavigate={(entry) => {
                if (!entry.is_read) markRead(entry);
                if (entry.path && entry.path !== '/panel/alerts') navigate(entry.path);
              }}
            />
          ))}
        </div>
      )}

      {pageCount > 1 && (
        <nav aria-label="صفحه‌بندی اعلان‌ها" className="flex items-center justify-center gap-3 rounded-xl border border-border-base bg-bg-elevated px-4 py-3">
          <button
            type="button"
            onClick={() => { setLoading(true); setPage((current) => Math.max(1, current - 1)); }}
            disabled={loading || page <= 1}
            className="inline-flex items-center gap-1 rounded-lg border border-border-base px-3 py-2 text-xs font-medium text-text-secondary transition-colors hover:bg-bg-hover disabled:cursor-not-allowed disabled:opacity-40"
          >
            <ChevronRight size={15} /> قبلی
          </button>
          <span className="text-xs tabular-nums text-text-muted">صفحه {page} از {pageCount}</span>
          <button
            type="button"
            onClick={() => { setLoading(true); setPage((current) => Math.min(pageCount, current + 1)); }}
            disabled={loading || page >= pageCount}
            className="inline-flex items-center gap-1 rounded-lg border border-border-base px-3 py-2 text-xs font-medium text-text-secondary transition-colors hover:bg-bg-hover disabled:cursor-not-allowed disabled:opacity-40"
          >
            بعدی <ChevronLeft size={15} />
          </button>
        </nav>
      )}
    </div>
  );
}

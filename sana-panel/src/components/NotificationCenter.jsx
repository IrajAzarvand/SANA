import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Bell, Check, ExternalLink, LoaderCircle } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { notificationsAPI } from '../api/services/fleet';
import { formatJalaliDateTime } from '../utils/dateUtils';

const alertKey = (alert) => `${alert.device_id}:${alert.id}`;

const gpsEventLabels = {
  commandResult: 'نتیجه اجرای فرمان',
  deviceOnline: 'اتصال مجدد دستگاه',
  deviceUnknown: 'وضعیت ارتباط نامشخص',
  deviceOffline: 'قطع ارتباط دستگاه',
  deviceInactive: 'عدم فعالیت دستگاه',
  queuedCommandSent: 'ارسال فرمان در صف',
  deviceMoving: 'شروع حرکت',
  deviceStopped: 'توقف خودرو',
  deviceOverspeed: 'سرعت غیرمجاز',
  overspeed: 'سرعت غیرمجاز',
  deviceFuelDrop: 'کاهش ناگهانی سوخت',
  deviceFuelIncrease: 'افزایش ناگهانی سوخت',
  geofenceEnter: 'ورود به محدوده جغرافیایی',
  geofenceExit: 'خروج از محدوده جغرافیایی',
  geofenceCrossed: 'عبور از محدوده جغرافیایی',
  proximityEnter: 'ورود به محدوده نزدیکی',
  proximityExit: 'خروج از محدوده نزدیکی',
  unaccompaniedMotion: 'حرکت بدون همراه',
  alarm: 'هشدار دستگاه',
  ignitionOn: 'روشن شدن سوئیچ',
  ignitionOff: 'خاموش شدن سوئیچ',
  driverChanged: 'تغییر راننده',
  media: 'رسانه جدید',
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

const localizeGpsAlert = (item) => {
  const attributes = item.attributes || {};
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

  const title = gpsEventLabels[item.type] || (item.type ? 'رویداد دستگاه' : 'رویداد ناشناخته');
  const message = item.type === 'alarm' && alarms.length
    ? `هشدار دستگاه: ${alarms.map((value) => alarmLabels[value] || 'هشدار دستگاه').join('، ')}`
    : ({
      deviceMoving: 'حرکت خودرو آغاز شد',
      deviceStopped: 'خودرو متوقف شد',
      deviceOverspeed: 'سرعت خودرو از حد مجاز عبور کرد',
      overspeed: 'هشدار سرعت غیرمجاز ثبت شد',
      deviceOffline: 'ارتباط دستگاه قطع شد',
      deviceOnline: 'ارتباط دستگاه برقرار شد',
      ignitionOn: 'سوئیچ خودرو روشن شد',
      ignitionOff: 'سوئیچ خودرو خاموش شد',
      geofenceEnter: 'خودرو وارد محدوده جغرافیایی شد',
      geofenceExit: 'خودرو از محدوده جغرافیایی خارج شد',
    }[item.type] || 'یک رویداد از دستگاه دریافت شد');

  return {
    ...item,
    title,
    message: [message, item.vehicle_plate || ''].filter(Boolean).join(' · '),
    detail: details.join(' · '),
  };
};

export default function NotificationCenter() {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [panelPosition, setPanelPosition] = useState({ top: 72, left: 12 });
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(false);
  const [updating, setUpdating] = useState('');
  const updatingRef = useRef('');
  const [error, setError] = useState('');
  const [feedCounts, setFeedCounts] = useState({ business: 0, gps: 0, announcements: 0 });

  const load = useCallback(async ({ showError = false } = {}) => {
    try {
      const { businessResult, gpsResult, announcementResult } = await notificationsAPI.list();

    if (businessResult.status === 'rejected' && gpsResult.status === 'rejected' && announcementResult?.status === 'rejected') {
      if (showError) setError('دریافت اعلان‌ها ناموفق بود. دوباره تلاش کنید.');
      return;
    }

    const businessItems = businessResult.status === 'fulfilled'
      ? (Array.isArray(businessResult.value?.results) ? businessResult.value.results : []).map((item) => ({
        ...item,
        notification_key: item.id,
        is_gps_alert: false,
        message: item.message || item.detail || '',
        is_read: Boolean(item.is_read),
      }))
      : null;
    const gpsItems = gpsResult.status === 'fulfilled'
      ? (Array.isArray(gpsResult.value?.results) ? gpsResult.value.results : []).map((item) => ({
        ...item,
        notification_key: alertKey(item),
        ...localizeGpsAlert(item),
        message: [localizeGpsAlert(item).message, item.device_imei ? `شناسه دستگاه: ${item.device_imei}` : ''].filter(Boolean).join(' · '),
        created_at: item.event_time,
        is_read: item.status !== 'unread',
        path: '/panel/alerts',
        is_gps_alert: true,
      }))
      : null;
    const announcementItems = announcementResult?.status === 'fulfilled'
      ? (Array.isArray(announcementResult.value?.results) ? announcementResult.value.results : []).map((item) => ({
        ...item,
        notification_key: `announcement:${item.announcement_id}`,
        message: item.body || '',
        created_at: item.published_at,
        is_read: Boolean(item.is_read),
        path: '/panel/alerts',
        is_announcement: true,
      }))
      : null;

    setFeedCounts((current) => ({
      business: businessResult.status === 'fulfilled'
        ? Number(businessResult.value?.counts?.unread_total ?? businessResult.value?.counts?.unread ?? (businessItems || []).filter((item) => !item.is_read).length)
        : current.business,
      gps: gpsResult.status === 'fulfilled'
        ? Number(gpsResult.value?.counts?.unread_total ?? gpsResult.value?.counts?.unread ?? (gpsItems || []).filter((item) => !item.is_read).length)
        : current.gps,
      announcements: announcementResult?.status === 'fulfilled'
        ? Number(announcementResult.value?.counts?.unread_total ?? announcementResult.value?.counts?.unread ?? (announcementItems || []).filter((item) => !item.is_read).length)
        : current.announcements,
    }));

    setItems((current) => {
      const currentBusiness = businessItems ?? current.filter((item) => !item.is_gps_alert && !item.is_announcement);
      const currentGps = gpsItems ?? current.filter((item) => item.is_gps_alert);
      const currentAnnouncements = announcementItems ?? current.filter((item) => item.is_announcement);
      return [...currentBusiness, ...currentGps, ...currentAnnouncements].sort(
        (a, b) => new Date(b.created_at || b.event_time) - new Date(a.created_at || a.event_time),
      );
    });
      if (showError) {
        setError(
          businessResult.status === 'rejected' || gpsResult.status === 'rejected' || announcementResult?.status === 'rejected'
            ? 'بخشی از اعلان‌ها موقتاً در دسترس نیست؛ دوباره تلاش کنید.'
            : '',
        );
      } else if (businessResult.status === 'fulfilled' && gpsResult.status === 'fulfilled' && announcementResult?.status === 'fulfilled') {
        setError('');
      }
    } catch {
      if (showError) setError('دریافت اعلان‌ها ناموفق بود. دوباره تلاش کنید.');
    }
  }, []);

  useEffect(() => {
    let alive = true;
    let timer;
    let running = false;

    const refresh = async () => {
      if (running) return;
      running = true;
      if (document.visibilityState === 'visible') {
        await load();
      }
      running = false;
      if (alive) {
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
    document.addEventListener('visibilitychange', refreshNow);

    return () => {
      alive = false;
      window.clearTimeout(timer);
      window.removeEventListener('sana:notifications-updated', refreshNow);
      window.removeEventListener('sana:personal-alerts-updated', refreshNow);
      document.removeEventListener('visibilitychange', refreshNow);
    };
  }, [load]);

  const unreadCount = feedCounts.business + feedCounts.gps + feedCounts.announcements;

  useEffect(() => {
    const publishCount = () => {
      window.dispatchEvent(new CustomEvent('sana:notification-count-updated', {
        detail: { count: unreadCount },
      }));
    };
    window.addEventListener('sana:notification-count-request', publishCount);
    publishCount();
    return () => window.removeEventListener('sana:notification-count-request', publishCount);
  }, [unreadCount]);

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

  const markRead = async (item) => {
    if (item.is_read) return true;
    const key = item.notification_key;
    if (!beginUpdate(key)) return false;
    try {
      if (item.is_gps_alert) {
        await notificationsAPI.markRead({ isGps: true, deviceId: item.device_id, eventId: item.id });
      } else if (item.is_announcement) {
        await notificationsAPI.markRead({ isAnnouncement: true, announcementId: item.announcement_id });
      } else {
        await notificationsAPI.markRead({ isGps: false, eventKey: item.id });
      }
      setItems((current) => current.map((entry) => entry.notification_key === key
        ? { ...entry, is_read: true, status: entry.status === 'unread' ? 'read' : entry.status }
        : entry));
      setFeedCounts((current) => ({
        ...current,
        [item.is_gps_alert ? 'gps' : item.is_announcement ? 'announcements' : 'business']: Math.max(0, current[item.is_gps_alert ? 'gps' : item.is_announcement ? 'announcements' : 'business'] - 1),
      }));
      window.dispatchEvent(new Event('sana:notifications-updated'));
      return true;
    } catch {
      setError('وضعیت خواندن اعلان ثبت نشد. دوباره تلاش کنید.');
      return false;
    } finally {
      endUpdate();
    }
  };

  const markAllRead = async () => {
    if (!beginUpdate('all')) return;
    try {
      const [businessResult, gpsResult, announcementResult] = await notificationsAPI.markAllRead();
      setItems((current) => current.map((item) => {
        if (item.is_gps_alert && gpsResult.status === 'fulfilled') {
          return { ...item, is_read: true, status: item.status === 'unread' ? 'read' : item.status };
        }
        if (item.is_announcement && announcementResult?.status === 'fulfilled') {
          return { ...item, is_read: true, status: 'read' };
        }
        if (!item.is_gps_alert && !item.is_announcement && businessResult.status === 'fulfilled') {
          return { ...item, is_read: true };
        }
        return item;
      }));
      setFeedCounts((current) => ({
        business: businessResult.status === 'fulfilled' ? 0 : current.business,
        gps: gpsResult.status === 'fulfilled' ? 0 : current.gps,
        announcements: announcementResult?.status === 'fulfilled' ? 0 : current.announcements,
      }));
      window.dispatchEvent(new Event('sana:notifications-updated'));
      if (businessResult.status === 'rejected' || gpsResult.status === 'rejected' || announcementResult?.status === 'rejected') {
        setError('خواندن همه اعلان‌ها به‌طور کامل انجام نشد.');
      }
    } catch {
      setError('خواندن همه اعلان‌ها ناموفق بود. دوباره تلاش کنید.');
    } finally {
      endUpdate();
    }
  };

  const openAll = () => {
    setOpen(false);
    navigate('/panel/alerts');
  };

  return (
    <div className="relative">
      <button
        type="button"
        onClick={(event) => {
          if (open) {
            setOpen(false);
            return;
          }
          const bell = event.currentTarget.getBoundingClientRect();
          const panelWidth = Math.min(352, window.innerWidth - 24);
          const maxLeft = Math.max(12, window.innerWidth - panelWidth - 12);
          setPanelPosition({
            top: Math.min(bell.bottom + 8, Math.max(12, window.innerHeight - 180)),
            left: Math.min(Math.max(12, bell.left), maxLeft),
          });
          setOpen(true);
          setError('');
          setLoading(true);
          load({ showError: true }).finally(() => setLoading(false));
        }}
        className="relative rounded-field p-2 text-text-secondary transition-colors hover:bg-bg-hover hover:text-text-primary"
        aria-label={unreadCount ? `اعلان‌ها، ${unreadCount} خوانده‌نشده` : 'اعلان‌ها'}
        aria-expanded={open}
      >
        <Bell size={20} />
        {unreadCount > 0 && <span className="absolute -right-0.5 -top-0.5 min-w-[17px] rounded-full bg-danger px-1 text-center text-[10px] leading-[17px] text-white">{unreadCount > 99 ? '99+' : unreadCount}</span>}
      </button>
      {open && createPortal(<>
        <div data-testid="notification-backdrop" className="fixed inset-0 z-[100]" onClick={() => setOpen(false)} />
        <section
          className="fixed z-[101] flex min-w-0 flex-col overflow-hidden rounded-xl border border-border-base bg-bg-overlay shadow-xl"
          style={{
            top: panelPosition.top,
            left: panelPosition.left,
            width: 'min(22rem, calc(100vw - 1.5rem))',
            maxHeight: `min(42rem, calc(100dvh - ${panelPosition.top}px - 0.75rem))`,
          }}
          aria-label="مرکز اعلان‌ها"
        >
          <header className="flex shrink-0 items-center justify-between gap-3 border-b border-border-base px-4 py-3">
            <div>
              <h3 className="text-sm font-semibold text-text-primary">اعلان‌ها</h3>
              <p className="mt-0.5 text-xs text-text-muted">{unreadCount} خوانده‌نشده</p>
            </div>
            {unreadCount > 0 && <button type="button" onClick={markAllRead} disabled={!!updating} aria-busy={updating === 'all' || undefined} className="text-xs text-brand-500 hover:underline disabled:opacity-50">{updating === 'all' ? 'در حال خواندن…' : 'خواندن همه'}</button>}
          </header>
          <div className="min-h-0 flex-1 overflow-y-auto">
            {loading ? <div className="flex justify-center py-8"><LoaderCircle size={20} className="animate-spin text-text-muted" /></div>
              : error ? <p className="px-4 py-5 text-xs text-danger">{error}</p>
              : items.length === 0 ? <p className="px-4 py-8 text-center text-sm text-text-muted">{unreadCount > 0 ? `${unreadCount} اعلان خوانده‌نشده در سوابق ثبت شده است؛ برای مشاهده و مدیریت آن‌ها صفحهٔ هشدارها را باز کنید.` : 'اعلانی برای نمایش وجود ندارد.'}</p>
              : <div className="divide-y divide-border-base">
              {items.slice(0, 10).map((item) => (
                <button
                  type="button"
                  key={item.notification_key}
                  onClick={() => markRead(item)}
                  disabled={!!updating}
                  aria-busy={updating === item.notification_key || undefined}
                  className={`flex w-full min-w-0 items-start gap-3 px-4 py-3 text-right transition-colors hover:bg-bg-hover ${!item.is_read ? 'bg-brand-500/5' : ''}`}
                >
                  <span className={`mt-1 h-2 w-2 shrink-0 rounded-full ${!item.is_read ? 'bg-brand-500' : 'bg-transparent'}`} />
                  <span className="min-w-0 flex-1">
                    <span className="block break-words text-xs font-medium text-text-primary [overflow-wrap:anywhere]">{item.title}</span>
                    <span data-latin-digits="true" className="mt-1 block break-words text-[11px] text-text-muted [overflow-wrap:anywhere]">{item.message}</span>
                    <span className="mt-1 block break-words text-[10px] text-text-muted [overflow-wrap:anywhere]">{item.created_at ? formatJalaliDateTime(item.created_at) : 'زمان نامشخص'}</span>
                  </span>
                  {updating === item.notification_key ? <LoaderCircle size={14} className="animate-spin text-text-muted" /> : !item.is_read ? <Check size={14} className="text-text-muted" /> : null}
                </button>
              ))}
              </div>}
          </div>
          <footer className="shrink-0 border-t border-border-base">
            <button type="button" onClick={openAll} className="flex w-full items-center justify-center gap-2 px-4 py-3 text-xs text-brand-500 hover:bg-bg-hover">
              مشاهده همه هشدارها <ExternalLink size={13} />
            </button>
          </footer>
        </section>
      </>, document.body)}
    </div>
  );
}

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { formatJalaliDateTime, formatTehranDateTimeLocal, tehranDateTimeToISOString, todayGregorian } from '../utils/dateUtils';
import { calculateReportMovementStats, isReportPointMoving, sortReportHistoryPoints } from '../utils/reportMovementStats';
import { Activity, CalendarClock, ChevronLeft, ChevronRight, CircleAlert, Download, Gauge, Play, Search, SkipBack, SkipForward } from 'lucide-react';
import apiClient from '../api/client';
import { getApiErrorMessage } from '../utils/apiErrorMessage.js';
import { TRACCAR_ATTRIBUTE_LABELS as attributeLabels } from '../utils/traccarAttributes';
import JalaliDatePicker from './JalaliDatePicker';
import LiveDeviceMap from '../../../sana-map/src/LiveDeviceMap';
import { rememberReportHistoryCursor } from '../utils/reportHistoryPagination.js';
import { MAP_PROVIDER, MAP_PROVIDERS } from '../../../sana-map/src/config';

const dateTimeLocal = (value) => formatTehranDateTimeLocal(value);
const datePart = (value) => value ? value.slice(0, 10) : '';
const timePart = (value) => value ? value.slice(11, 16) : '';
const composeDateTime = (date, time) => date && time ? `${date}T${time}` : '';
const toApiDate = (value) => tehranDateTimeToISOString(value);
const formatDate = (value) => value ? formatJalaliDateTime(value) : '—';
const formatNumeric = (value, maximumFractionDigits = 2) => {
  if (value === null || value === undefined || value === '') return '—';
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return String(value);
  return new Intl.NumberFormat('en-US', {
    useGrouping: false,
    maximumFractionDigits,
  }).format(numeric);
};
const showValue = (value, suffix = '', maximumFractionDigits = 2) =>
  value === null || value === undefined || value === '' ? '—' : `${formatNumeric(value, maximumFractionDigits)}${suffix}`;
const attributeDescriptions = {
  priority: 'اولویت بسته اطلاعاتی AVL ارسالی دستگاه است، نه سطح خطر یا دکمه اضطراری. Low یعنی عادی، High یعنی ارسال فوری رویداد از طریق GPRS و Panic یعنی اولویت بالا با امکان ارسال از طریق SMS در صورت قطع GPRS، مشروط به فعال بودن ارسال SMS و تنظیم شماره مقصد.',
  io200: 'وضعیت حالت خواب دستگاه: ۰ بدون خواب، ۱ خواب GPS، ۲ خواب عمیق، ۳ خواب آنلاین و ۴ خواب فوق‌عمیق. در حالت‌های خواب، نحوه فعالیت و ارسال اطلاعات دستگاه متفاوت است.',
  io69: 'وضعیت گیرنده ماهواره‌ای GNSS: ۰ خاموش، ۱ روشن و دارای موقعیت معتبر، ۲ روشن بدون موقعیت معتبر و ۳ در حالت خواب GNSS.',
  pdop: 'شاخص هندسی دقت موقعیت‌یابی ماهواره‌ای است. هرچه عدد PDOP کمتر باشد، آرایش ماهواره‌ها برای محاسبه موقعیت مناسب‌تر و دقت بالقوه بهتر است؛ این عدد درصد خطا نیست.',
  io68: 'جریان الکتریکی باتری داخلی دستگاه را نشان می‌دهد و معمولاً با میلی‌آمپر (mA) گزارش می‌شود. برای تشخیص شارژ یا مصرف، علامت مقدار را با توجه به شیوه گزارش‌دهی دستگاه تفسیر کنید.',
  operator: 'شناسه یا نام اپراتور شبکه تلفن همراهی که سیم‌کارت دستگاه در حال حاضر به آن متصل است.',
  power: 'ولتاژ برق ورودی دستگاه از برق خودرو را نشان می‌دهد؛ افت این مقدار می‌تواند نشانه قطع یا کاهش تغذیه اصلی باشد.',
  voltage: 'مقدار ولتاژ گزارش‌شده توسط دستگاه. نوع منبع آن به کلید داده بستگی دارد.',
  rssi: 'قدرت سیگنال شبکه تلفن همراه را نشان می‌دهد. مقدار بالاتر معمولاً به معنی دریافت بهتر سیگنال است؛ مقیاس دقیق به داده ارسالی دستگاه بستگی دارد.',
  gsm: 'قدرت سیگنال شبکه تلفن همراه را نشان می‌دهد. مقدار بالاتر معمولاً به معنی دریافت بهتر سیگنال است؛ مقیاس دقیق به داده ارسالی دستگاه بستگی دارد.',
  odometer: 'مسافت‌سنج تجمعی گزارش‌شده توسط دستگاه است. این مقدار با مسافت محاسبه‌شده در بازه گزارش یا مسافت کل محاسباتی Traccar لزوماً یکسان نیست.',
  totalDistance: 'مسافت تجمعی محاسبه‌شده در سامانه از داده‌های موقعیت است و ممکن است با کیلومترشمار داخلی دستگاه اختلاف داشته باشد.',
  hours: 'مدت تجمعی کارکرد موتور یا ورودی مربوط به کارکرد را نشان می‌دهد. واحد و مبنای شمارش به منبع داده دستگاه وابسته است.',
  engineHours: 'مدت تجمعی کارکرد موتور را نشان می‌دهد. این مقدار با مدت روشن‌بودن سوئیچ یا مدت بازه گزارش الزاماً برابر نیست.',
  external_voltage: 'ولتاژ برق ورودی دستگاه از برق خودرو را نشان می‌دهد؛ افت این مقدار می‌تواند نشانه قطع یا کاهش تغذیه اصلی باشد.',
  gsm_signal: 'قدرت سیگنال شبکه تلفن همراه را نشان می‌دهد. مقدار بالاتر معمولاً به معنی دریافت بهتر سیگنال است؛ مقیاس دقیق به داده ارسالی دستگاه بستگی دارد.',
  engine_hours: 'مدت تجمعی کارکرد موتور را نشان می‌دهد. این مقدار با مدت روشن‌بودن سوئیچ یا مدت بازه گزارش الزاماً برابر نیست.',
};
const attributePrecision = (key = '') => {
  const normalized = String(key).replace(/([A-Z])/g, '_$1').toLowerCase();
  if (/(^|_)(latitude|longitude|lat|lon|lng)(_|$)/.test(normalized)) return 6;
  if (/(^|_)(speed|velocity)(_|$)/.test(normalized)) return 1;
  if (/(^|_)(heading|course|satellites|sat|rssi|gsm|signal|event|status|count|index)(_|$)/.test(normalized)) return 0;
  if (/(voltage|battery|power|fuel|hdop|accuracy|altitude|odometer|distance|hours|temperature|rpm|frequency)/.test(normalized)) return 2;
  return 2;
};
const formatAttributeValue = (value, key = '') => {
  if (value === null || value === undefined || value === '') return '—';
  if (typeof value === 'boolean') return value ? 'بله' : 'خیر';
  if (typeof value === 'number') return formatNumeric(value, attributePrecision(key));
  if (Array.isArray(value)) return JSON.stringify(value.map((item) => (
    typeof item === 'number' ? formatNumeric(item, attributePrecision(key)) :
      item && typeof item === 'object' ? JSON.parse(formatAttributeValue(item, key)) : item
  )));
  if (typeof value === 'object') {
    return JSON.stringify(Object.fromEntries(Object.entries(value).map(([childKey, childValue]) => [
      childKey,
      typeof childValue === 'number' ? formatNumeric(childValue, attributePrecision(childKey)) :
        childValue && typeof childValue === 'object' ? JSON.parse(formatAttributeValue(childValue, childKey)) : childValue,
    ])));
  }
  return String(value);
};
const formatAttributeLabel = (key) => attributeLabels[key] || key.replace(/([A-Z])/g, ' $1').replace(/[_-]+/g, ' ').trim();

function AttributeLabel({ label, description, tooltipId, activeTooltipId, onToggle }) {
  const open = activeTooltipId === tooltipId;
  if (!description) return <span>{label}</span>;
  return (
    <span data-attribute-tooltip className="relative inline-block max-w-full align-middle">
      <button
        type="button"
        onClick={() => onToggle(open ? null : tooltipId)}
        aria-expanded={open}
        className="cursor-help text-right text-inherit underline decoration-dotted decoration-text-muted/50 underline-offset-2"
      >
        {label}
      </button>
      <span
        role="tooltip"
        className={`absolute bottom-full right-0 z-[1300] mb-1.5 ${open ? 'block' : 'hidden'} w-64 max-w-[80vw] whitespace-normal rounded-lg border border-border-base bg-bg-elevated px-2.5 py-2 text-[10px] font-normal leading-5 text-text-primary shadow-xl `}
      >
        {description}
      </span>
    </span>
  );
}
const pointCoordinates = (point) => [
  Number(point.matched_latitude ?? point.latitude),
  Number(point.matched_longitude ?? point.longitude),
];
const distanceBetween = (a, b) => {
  const [lat1, lon1] = pointCoordinates(a).map((value) => value * Math.PI / 180);
  const [lat2, lon2] = pointCoordinates(b).map((value) => value * Math.PI / 180);
  if (![lat1, lon1, lat2, lon2].every(Number.isFinite)) return 0;
  const dLat = lat2 - lat1;
  const dLon = lon2 - lon1;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLon / 2) ** 2;
  return 6371 * 2 * Math.atan2(Math.sqrt(h), Math.sqrt(1 - h));
};
const formatDuration = (milliseconds) => {
  if (!Number.isFinite(milliseconds) || milliseconds < 0) return '—';
  const totalMinutes = Math.floor(milliseconds / 60000);
  const days = Math.floor(totalMinutes / 1440);
  const hours = Math.floor((totalMinutes % 1440) / 60);
  const minutes = totalMinutes % 60;
  return [days ? `${days} روز` : '', hours ? `${hours} ساعت` : '', `${minutes} دقیقه`].filter(Boolean).join(' و ');
};

function normalizeList(payload) {
  return Array.isArray(payload) ? payload : Array.isArray(payload?.results) ? payload.results : [];
}
async function getAllPages(path) {
  let url = path;
  const items = [];
  const visited = new Set();
  let pageCount = 0;
  while (url) {
    if (visited.has(url)) {
      throw new Error('صفحه‌بندی فهرست دستگاه‌ها تکراری است؛ دریافت متوقف شد.');
    }
    if (pageCount >= 200) {
      throw new Error('فهرست بیش از حد بزرگ است؛ لطفاً با پشتیبانی تماس بگیرید.');
    }
    visited.add(url);
    pageCount += 1;
    const { data } = await apiClient.get(url);
    items.push(...normalizeList(data));
    url = !Array.isArray(data) ? data?.next || null : null;
  }
  return items;
}

export default function DeviceReportPlayback({ isSiteAdmin }) {
  const [devices, setDevices] = useState([]);
  const [assignments, setAssignments] = useState([]);
  const [loadingDevices, setLoadingDevices] = useState(true);
  const [search, setSearch] = useState('');
  const [devicePickerOpen, setDevicePickerOpen] = useState(false);
  const [deviceId, setDeviceId] = useState('');
  const [metadata, setMetadata] = useState(null);
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  // Keep time drafts independently so choosing a time before its date does not discard it.
  const [fromTime, setFromTime] = useState('00:00');
  const [toTime, setToTime] = useState('23:59');
  const [provider, setProvider] = useState(MAP_PROVIDER);
  const [points, setPoints] = useState([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [hasUnmatchedCoordinates, setHasUnmatchedCoordinates] = useState(false);
  const [activeAttributeTooltip, setActiveAttributeTooltip] = useState(null);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [pointIndex, setPointIndex] = useState(0);
  const searchInputRef = useRef(null);
  const dateSelectionTouchedRef = useRef(false);
  const historyRequestIdRef = useRef(0);
  const historyAbortControllerRef = useRef(null);
  const isPlaying = playing && pointIndex < points.length - 1;
  const progress = points.length > 1 ? (pointIndex / (points.length - 1)) * 100 : 0;

  const resetReportState = () => {
    historyRequestIdRef.current += 1;
    historyAbortControllerRef.current?.abort();
    historyAbortControllerRef.current = null;
    dateSelectionTouchedRef.current = false;
    setMetadata(null);
    setFrom('');
    setTo('');
    setFromTime('00:00');
    setToTime('23:59');
    setPoints([]);
    setLoadingHistory(false);
    setPointIndex(0);
    setPlaying(false);
    setNotice('');
    setHasUnmatchedCoordinates(false);
    setError('');
  };

  useEffect(() => () => {
    historyRequestIdRef.current += 1;
    historyAbortControllerRef.current?.abort();
  }, []);

  const invalidateHistoryRequest = () => {
    historyRequestIdRef.current += 1;
    historyAbortControllerRef.current?.abort();
    historyAbortControllerRef.current = null;
    setLoadingHistory(false);
    setPlaying(false);
    setPoints([]);
    setPointIndex(0);
    setHasUnmatchedCoordinates(false);
    setNotice('');
  };

  useEffect(() => {
    if (!activeAttributeTooltip) return undefined;
    const closeOnOutsidePointer = (event) => {
      if (!event.target.closest?.('[data-attribute-tooltip]')) {
        setActiveAttributeTooltip(null);
      }
    };
    document.addEventListener('pointerdown', closeOnOutsidePointer);
    return () => document.removeEventListener('pointerdown', closeOnOutsidePointer);
  }, [activeAttributeTooltip]);

  useEffect(() => {
    let active = true;

    // Device selection must not depend on optional driver-assignment metadata.
    getAllPages('/devices/?page_size=1000')
      .then((deviceRows) => {
        if (active) setDevices(deviceRows);
      })
      .catch((err) => {
        if (active) {
          setError(err.response?.data?.detail || 'دریافت فهرست دستگاه‌های مجاز ناموفق بود.');
        }
      })
      .finally(() => {
        if (active) setLoadingDevices(false);
      });

    getAllPages('/driver-vehicle-assignments/?page_size=1000')
      .then((assignmentRows) => {
        if (active) setAssignments(assignmentRows);
      })
      .catch(() => {
        // IMEI, SIM and vehicle plate remain searchable without driver metadata.
        if (active) setAssignments([]);
      });

    return () => { active = false; };
  }, []);

  const assignmentsByPlate = useMemo(() => {
    const grouped = new Map();
    assignments.forEach((assignment) => {
      const plate = assignment.vehicle_plate || '';
      if (!plate) return;
      if (!grouped.has(plate)) grouped.set(plate, []);
      grouped.get(plate).push(assignment);
    });
    return grouped;
  }, [assignments]);

  const searchableDevices = useMemo(() => devices.map((device) => {
    const plate = device.vehicle_plate || '';
    const driverNames = (assignmentsByPlate.get(plate) || [])
      .map((assignment) => assignment.driver_name || '')
      .filter(Boolean);
    return { ...device, driverNames, searchText: [device.imei, device.sim_number, plate, device.customer_name, ...driverNames].join(' ').toLocaleLowerCase() };
  }), [devices, assignmentsByPlate]);

  const filteredDevices = useMemo(() => {
    const query = search.trim().toLocaleLowerCase();
    if (!query) return searchableDevices;
    return searchableDevices.filter((device) => device.searchText.includes(query));
  }, [search, searchableDevices]);

  const selectedDevice = devices.find((item) => String(item.id) === String(deviceId));
  const deviceLabel = (device) => [
    device.imei,
    device.sim_number ? `SIM ${device.sim_number}` : '',
    device.vehicle_plate || '',
    ...(device.driverNames || []),
  ].filter(Boolean).join(' · ');

  useEffect(() => {
    if (!deviceId) return undefined;
    let active = true;
    apiClient.get('/devices/report-history/', { params: { device_id: deviceId, metadata: 'true' } })
      .then(({ data }) => {
        if (!active) return;
        setMetadata(data);
        if (!dateSelectionTouchedRef.current) {
          const todayDate = todayGregorian();
          const todayStart = `${todayDate}T00:00`;
          const todayEnd = `${todayDate}T23:59`;
          let initialStart = todayStart;
          let initialEnd = todayEnd;

          // Customer reports must stay inside the authorized contract/access window.
          if (!isSiteAdmin && data.range_start && data.range_end) {
            const rangeStart = dateTimeLocal(data.range_start);
            const rangeEnd = dateTimeLocal(data.range_end);
            if (rangeStart && rangeStart > initialStart) initialStart = rangeStart;
            if (rangeEnd && rangeEnd < initialEnd) initialEnd = rangeEnd;

            // If today's date is outside the authorized window, keep the default
            // on the nearest permitted boundary rather than creating an invalid range.
            if (initialStart > initialEnd) {
              const boundary = todayStart > rangeEnd ? rangeEnd : rangeStart;
              initialStart = boundary;
              initialEnd = boundary;
            }
          }

          setFrom(initialStart);
          setTo(initialEnd);
          setFromTime(timePart(initialStart) || '00:00');
          setToTime(timePart(initialEnd) || '23:59');
        }
      })
      .catch((err) => { if (active) setError(err.response?.data?.detail || 'دریافت محدوده مجاز دستگاه ناموفق بود.'); });
    return () => { active = false; };
  }, [deviceId, isSiteAdmin]);

  const loadHistory = useCallback(async () => {
    if (!deviceId) {
      setError('ابتدا یک دستگاه را از فهرست انتخاب کنید.');
      return;
    }
    const startDate = toApiDate(from);
    const endDate = toApiDate(to);
    if (!startDate || !endDate) {
      setError('تاریخ و ساعت شروع و پایان را کامل انتخاب کنید.');
      return;
    }
    if (new Date(startDate).getTime() > new Date(endDate).getTime()) {
      setError('زمان شروع باید قبل از زمان پایان باشد.');
      return;
    }
    historyAbortControllerRef.current?.abort();
    const abortController = new AbortController();
    historyAbortControllerRef.current = abortController;
    const requestId = ++historyRequestIdRef.current;
    setLoadingHistory(true);
    setPlaying(false);
    setError('');
    setNotice('');
    setHasUnmatchedCoordinates(false);
    setPoints([]);
    setPointIndex(0);
    try {
      const pointsById = new Map();
      const seenCursors = new Set();
      let cursor = null;
      let page = 0;
      do {
        const params = {
          device_id: deviceId,
          from: startDate,
          to: endDate,
        };
        if (cursor) Object.assign(params, cursor);
        const { data } = await apiClient.get('/devices/report-history/', {
          params,
          timeout: 60000,
          signal: abortController.signal,
        });
        if (requestId !== historyRequestIdRef.current) return;
        const pagePoints = (data.points || []).filter((point) => {
          const isValidPair = (latitude, longitude) => {
            const lat = Number(latitude);
            const lng = Number(longitude);
            return latitude !== null && latitude !== undefined && longitude !== null && longitude !== undefined
              && Number.isFinite(lat) && Number.isFinite(lng)
              && lat >= -90 && lat <= 90 && lng >= -180 && lng <= 180;
          };
          return isValidPair(point.matched_latitude, point.matched_longitude)
            || isValidPair(point.latitude, point.longitude);
        });
        pagePoints.forEach((point) => pointsById.set(String(point.id), point));
        if (pointsById.size > 100000) {
          throw new Error('بازه انتخابی برای بازپخش بسیار بزرگ است؛ لطفاً بازه زمانی کوتاه‌تری انتخاب کنید.');
        }
        cursor = data.next_cursor || null;
        rememberReportHistoryCursor(cursor, seenCursors);
        page += 1;
        if (page >= 20 && cursor) {
          throw new Error('بازه انتخابی برای بازپخش بسیار بزرگ است؛ لطفاً بازه زمانی کوتاه‌تری انتخاب کنید.');
        }
      } while (cursor);
      const visiblePoints = sortReportHistoryPoints([...pointsById.values()]);
      setPoints(visiblePoints);
      setHasUnmatchedCoordinates(visiblePoints.some((point) =>
        point.matched_latitude == null || point.matched_longitude == null
      ));
      if (pointsById.size === 0) setNotice('در این بازه نقطه مکانی معتبر ثبت نشده است.');
    } catch (err) {
      if (requestId === historyRequestIdRef.current) {
        setError(getApiErrorMessage(err));
      }
    } finally {
      if (historyAbortControllerRef.current === abortController) {
        historyAbortControllerRef.current = null;
      }
      if (requestId === historyRequestIdRef.current) setLoadingHistory(false);
    }
  }, [deviceId, from, to]);

  useEffect(() => {
    if (!playing || points.length < 2 || pointIndex >= points.length - 1) return undefined;
    const timer = window.setTimeout(() => {
      setPointIndex((current) => Math.min(current + 1, points.length - 1));
    }, Math.max(150, 900 / speed));
    return () => window.clearTimeout(timer);
  }, [playing, points.length, pointIndex, speed]);

  const routeSegments = useMemo(() => {
    const colorForSpeed = (value) => {
      const speedValue = Number(value);
      if (!Number.isFinite(speedValue) || speedValue < 20) return { color: '#2563EB', speedBand: '0-20' };
      if (speedValue < 40) return { color: '#16A34A', speedBand: '20-40' };
      if (speedValue < 60) return { color: '#EAB308', speedBand: '40-60' };
      if (speedValue < 80) return { color: '#F97316', speedBand: '60-80' };
      return { color: '#DC2626', speedBand: '80+' };
    };
    const segments = [];
    for (let index = 1; index < points.length; index += 1) {
      const previous = points[index - 1];
      const current = points[index];
      const previousLat = previous.matched_latitude ?? previous.latitude;
      const previousLng = previous.matched_longitude ?? previous.longitude;
      const currentLat = current.matched_latitude ?? current.latitude;
      const currentLng = current.matched_longitude ?? current.longitude;
      if ([previousLat, previousLng, currentLat, currentLng].some((value) => value == null || !Number.isFinite(Number(value)))) continue;
      const band = colorForSpeed(current.speed ?? previous.speed ?? 0);
      const coordinates = [[Number(previousLat), Number(previousLng)], [Number(currentLat), Number(currentLng)]];
      const last = segments[segments.length - 1];
      if (last && last.speedBand === band.speedBand && last.coordinates[last.coordinates.length - 1][0] === coordinates[0][0] && last.coordinates[last.coordinates.length - 1][1] === coordinates[0][1]) {
        last.coordinates.push(coordinates[1]);
      } else {
        segments.push({ ...band, coordinates });
      }
    }
    return segments;
  }, [points]);

  const reportStats = useMemo(() => {
    if (!points.length) return null;
    let distanceKm = 0;
    for (let index = 1; index < points.length; index += 1) {
      const previousTime = new Date(points[index - 1].device_time).getTime();
      const currentTime = new Date(points[index].device_time).getTime();
      const elapsedHours = (currentTime - previousTime) / 3600000;
      if (!Number.isFinite(elapsedHours) || elapsedHours <= 0 || elapsedHours > (10 / 60)) continue;
      const segmentKm = distanceBetween(points[index - 1], points[index]);
      if (segmentKm / elapsedHours <= 180) distanceKm += segmentKm;
    }
    const speeds = points.filter((point) => point.speed != null && point.speed !== '')
      .map((point) => Number(point.speed)).filter(Number.isFinite);
    const movingPoints = points.filter(isReportPointMoving).length;
    const start = new Date(points[0].device_time).getTime();
    const end = new Date(points[points.length - 1].device_time).getTime();
    return {
      distanceKm,
      maxSpeed: speeds.length ? speeds.reduce((maximum, value) => Math.max(maximum, value), -Infinity) : null,
      averageSpeed: speeds.length ? speeds.reduce((sum, value) => sum + value, 0) / speeds.length : null,
      duration: end - start,
      movingPoints,
      stoppedPoints: points.length - movingPoints,
    };
  }, [points]);

  const advancedStats = useMemo(() => {
    if (!points.length) return null;
    const movementStats = calculateReportMovementStats(points);
    const ignitionState = (point) => typeof point.ignition === 'boolean' ? point.ignition : null;
    let ignitionOnMs = 0;
    let ignitionOffMs = 0;
    let unknownIgnitionMs = 0;

    for (let index = 1; index < points.length; index += 1) {
      const previous = points[index - 1];
      const current = points[index];
      const previousTime = new Date(previous.device_time).getTime();
      const currentTime = new Date(current.device_time).getTime();
      const delta = currentTime - previousTime;
      if (!Number.isFinite(delta) || delta <= 0 || delta > 600000) continue;
      const ignition = ignitionState(previous);
      if (ignition === true) ignitionOnMs += delta;
      else if (ignition === false) ignitionOffMs += delta;
      else unknownIgnitionMs += delta;
    }

    const speedSamples = points.filter((point) => point.speed != null
      && point.speed !== '' && Number.isFinite(Number(point.speed)));
    const sampleCount = 36;
    const sampledSpeeds = speedSamples.length <= sampleCount
      ? speedSamples.map((point) => Number(point.speed))
      : Array.from({ length: sampleCount }, (_, index) => Number(
        speedSamples[Math.round(index * (speedSamples.length - 1) / (sampleCount - 1))].speed
      ));

    return {
      ...movementStats,
      ignitionOnMs,
      ignitionOffMs,
      unknownIgnitionMs,
      speedSampleCount: speedSamples.length,
      sampledSpeeds,
      maxSample: Math.max(1, ...sampledSpeeds),
      minSpeed: speedSamples.length ? Math.min(...speedSamples.map((point) => Number(point.speed))) : 0,
    };
  }, [points]);

  const exportCsv = () => {
    if (!points.length) return;
    const columns = ['device_time', 'server_received_at', 'latitude', 'longitude', 'matched_latitude', 'matched_longitude', 'speed', 'heading', 'altitude', 'accuracy', 'gps_valid', 'motion', 'ignition', 'satellites', 'battery_voltage', 'external_voltage', 'gsm_signal', 'odometer', 'engine_hours', 'fuel_level', 'attributes'];
    const escapeCsv = (value) => {
      const raw = value && typeof value === 'object' ? JSON.stringify(value) : String(value ?? '');
      return `"${raw.replace(/"/g, '""')}"`;
    };
    const rows = [columns.join(','), ...points.map((point) => columns.map((key) => escapeCsv(point[key])).join(','))];
    const blob = new Blob(['\uFEFF', rows.join('\r\n')], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = `sana-device-${deviceId}-report.csv`;
    anchor.click();
    URL.revokeObjectURL(url);
  };

  const currentPoint = points[pointIndex] || null;
  const mapPosition = useMemo(() => {
    if (!currentPoint) return [];
    const latitude = currentPoint.matched_latitude ?? currentPoint.latitude;
    const longitude = currentPoint.matched_longitude ?? currentPoint.longitude;
    if (latitude === null || longitude === null || latitude === undefined || longitude === undefined) return [];
    return [{
      device_id: Number(deviceId),
      imei: selectedDevice?.imei || metadata?.device?.imei || '',
      vehicle_plate: selectedDevice?.vehicle_plate || metadata?.device?.vehicle_plate || null,
      latitude: Number(latitude),
      longitude: Number(longitude),
      speed: Number(currentPoint.speed || 0),
      heading: currentPoint.heading === null ? null : Number(currentPoint.heading),
      device_time: currentPoint.device_time,
      last_seen: currentPoint.server_received_at,
      attributes: currentPoint.attributes && typeof currentPoint.attributes === 'object' ? currentPoint.attributes : {},
      // The playback point has already passed backend coordinate/fix validation.
      // Leaflet providers require this explicit flag before rendering a marker.
      has_position: true,
      position_is_current: Boolean(currentPoint.gps_valid),
      position_is_matched: currentPoint.matched_latitude != null && currentPoint.matched_longitude != null,
      status: isReportPointMoving(currentPoint) ? 'moving' : 'stopped',
    }];
  }, [currentPoint, deviceId, selectedDevice, metadata]);

  const moveBy = (delta) => {
    setPlaying(false);
    setPointIndex((index) => Math.min(Math.max(0, index + delta), Math.max(0, points.length - 1)));
  };

  const attributes = currentPoint?.attributes && typeof currentPoint.attributes === 'object' ? currentPoint.attributes : {};
  const localToday = new Date();
  const todayDate = `${localToday.getFullYear()}-${String(localToday.getMonth() + 1).padStart(2, '0')}-${String(localToday.getDate()).padStart(2, '0')}`;
  const allowedStartDate = !isSiteAdmin && metadata?.range_start
    ? datePart(dateTimeLocal(metadata.range_start))
    : null;
  const metadataEndDate = !isSiteAdmin && metadata?.range_end
    ? datePart(dateTimeLocal(metadata.range_end))
    : todayDate;
  const allowedEndDate = !isSiteAdmin
    ? (metadataEndDate < todayDate ? metadataEndDate : todayDate)
    : null;


  return (
    <section className="min-w-0 space-y-3">
      <div className="rounded-xl border border-border-base bg-bg-elevated p-3">
        <div className="grid min-w-0 grid-cols-1 gap-2 lg:grid-cols-[minmax(220px,1.15fr)_minmax(180px,1fr)_minmax(180px,1fr)_auto] lg:items-end">
          <div className="relative min-w-0">
            <label htmlFor="device-report-search" className="mb-1 block text-[11px] font-medium text-text-muted">دستگاه</label>
            <div className="relative">
              <Search size={15} className="absolute right-3 top-1/2 -translate-y-1/2 text-text-muted" />
              <input
                ref={searchInputRef}
                id="device-report-search"
                role="combobox"
                aria-autocomplete="list"
                aria-expanded={devicePickerOpen}
                aria-controls="device-report-options"
                autoComplete="off"
                value={search}
                onFocus={() => setDevicePickerOpen(true)}
                onBlur={() => setDevicePickerOpen(false)}
                onChange={(event) => {
                  resetReportState();
                  setSearch(event.target.value);
                  setDeviceId('');
                  setDevicePickerOpen(true);
                }}
                placeholder={loadingDevices ? 'در حال دریافت دستگاه‌ها…' : 'جست‌وجوی شناسه، پلاک یا راننده'}
                disabled={loadingDevices}
                className="w-full rounded-lg border border-border-base bg-bg-base py-2.5 pr-9 pl-3 text-sm text-text-primary outline-none focus:border-brand-400 disabled:opacity-60"
              />
              {devicePickerOpen && (
                <div id="device-report-options" role="listbox" className="absolute inset-x-0 top-full z-[1200] mt-1 max-h-64 overflow-y-auto rounded-xl border border-border-base bg-bg-elevated p-1 shadow-xl">
                  {filteredDevices.length > 0 ? filteredDevices.slice(0, 100).map((device) => (
                    <button
                      key={device.id}
                      type="button"
                      role="option"
                      aria-selected={String(device.id) === String(deviceId)}
                      onMouseDown={(event) => event.preventDefault()}
                      onClick={() => {
                        resetReportState();
                        setDeviceId(String(device.id));
                        setSearch(deviceLabel(device));
                        setDevicePickerOpen(false);
                      }}
                      className={`block w-full rounded-lg px-3 py-2 text-right text-sm transition hover:bg-brand-500/10 ${String(device.id) === String(deviceId) ? 'bg-brand-500/10 text-brand-600' : 'text-text-primary'}`}
                    >
                      <span data-latin-digits="true" className="block font-medium">{device.imei || `دستگاه ${device.id}`}</span>
                      <span data-latin-digits="true" className="mt-0.5 block text-xs text-text-muted">
                        {[device.sim_number ? `سیم‌کارت: ${device.sim_number}` : '', device.vehicle_plate ? `پلاک: ${device.vehicle_plate}` : '', ...(device.driverNames || [])].filter(Boolean).join(' · ') || 'اطلاعات تکمیلی ثبت نشده'}
                      </span>
                    </button>
                  )) : <p className="px-3 py-3 text-sm text-text-muted">دستگاهی با این عبارت پیدا نشد.</p>}
                </div>
              )}
            </div>
          </div>

          <div className="min-w-0">
            <label className="mb-1 block text-[11px] font-medium text-text-muted">شروع بازه</label>
            <JalaliDatePicker
              value={from ? `${datePart(from)}T12:00:00` : ''}
              onChange={(value) => {
                invalidateHistoryRequest();
                dateSelectionTouchedRef.current = true;
                setError('');
                setFrom(composeDateTime(value, fromTime));
              }}
              showTime
              timeValue={fromTime}
              onTimeChange={(value) => {
                invalidateHistoryRequest();
                dateSelectionTouchedRef.current = true;
                setError('');
                setFromTime(value);
                setFrom((current) => datePart(current) ? composeDateTime(datePart(current), value) : current);
              }}
              minTime={!isSiteAdmin && metadata?.range_start && datePart(from) === datePart(dateTimeLocal(metadata.range_start)) ? timePart(dateTimeLocal(metadata.range_start)) : null}
              maxTime={!isSiteAdmin && metadata?.range_end && datePart(from) === datePart(dateTimeLocal(metadata.range_end)) ? timePart(dateTimeLocal(metadata.range_end)) : null}
              minDate={allowedStartDate}
              maxDate={allowedEndDate}
              placeholder="انتخاب تاریخ و ساعت شروع"
              className="[&>div>input]:!py-2"
            />
          </div>

          <div className="min-w-0">
            <label className="mb-1 block text-[11px] font-medium text-text-muted">پایان بازه</label>
            <JalaliDatePicker
              value={to ? `${datePart(to)}T12:00:00` : ''}
              onChange={(value) => {
                invalidateHistoryRequest();
                dateSelectionTouchedRef.current = true;
                setError('');
                setTo(composeDateTime(value, toTime));
              }}
              showTime
              timeValue={toTime}
              onTimeChange={(value) => {
                invalidateHistoryRequest();
                dateSelectionTouchedRef.current = true;
                setError('');
                setToTime(value);
                setTo((current) => datePart(current) ? composeDateTime(datePart(current), value) : current);
              }}
              minTime={!isSiteAdmin && metadata?.range_start && datePart(to) === datePart(dateTimeLocal(metadata.range_start)) ? timePart(dateTimeLocal(metadata.range_start)) : null}
              maxTime={!isSiteAdmin && metadata?.range_end && datePart(to) === datePart(dateTimeLocal(metadata.range_end)) ? timePart(dateTimeLocal(metadata.range_end)) : null}
              minDate={allowedStartDate}
              maxDate={allowedEndDate}
              placeholder="انتخاب تاریخ و ساعت پایان"
              className="[&>div>input]:!py-2"
            />
          </div>

          <div className="flex min-w-0 gap-2">
            <button type="button" onClick={loadHistory} disabled={loadingHistory || !deviceId} className="inline-flex min-h-10 flex-1 items-center justify-center gap-2 rounded-lg bg-brand-500 px-4 py-2 text-sm font-semibold text-white transition hover:bg-brand-600 disabled:cursor-not-allowed disabled:opacity-60 lg:flex-none">
              <CalendarClock size={16} className={loadingHistory ? 'animate-pulse' : ''} />
              {loadingHistory ? (points.length ? 'در حال دریافت ادامه مسیر…' : 'در حال دریافت…') : 'نمایش گزارش'}
            </button>
            <label className="flex items-center gap-1.5 rounded-lg border border-border-base bg-bg-base px-2 text-xs text-text-secondary">
              <span className="sr-only">نقشه</span>
              <select aria-label="انتخاب ارائه‌دهنده نقشه" value={provider} onChange={(event) => setProvider(event.target.value)} className="max-w-[112px] bg-bg-base py-2 text-xs text-text-primary outline-none">
                <option className="bg-bg-base text-text-primary" value={MAP_PROVIDERS.LEAFLET_OSM}>OpenStreetMap</option>
                <option className="bg-bg-base text-text-primary" value={MAP_PROVIDERS.NESHAN_LEAFLET}>نشان</option>
              </select>
            </label>
          </div>
        </div>
        {!isSiteAdmin && metadata?.range_start && (
          <p className="mt-2 text-[10px] text-text-muted">محدوده مجاز دستگاه: {formatDate(metadata.range_start)} تا {formatDate(metadata.range_end)}</p>
        )}
      </div>

      {error && <div role="alert" className="flex items-center gap-2 rounded-lg border border-danger/20 bg-danger/5 px-3 py-2 text-xs text-danger"><CircleAlert size={15} className="shrink-0" />{error}</div>}
      {notice && <div className="flex items-center gap-2 rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-xs text-text-primary"><CircleAlert size={15} className="shrink-0" />{notice}</div>}

      <div className="relative isolate h-[min(76vh,820px)] min-h-[520px] overflow-hidden rounded-2xl border border-border-base bg-bg-base shadow-sm">
        <LiveDeviceMap positions={mapPosition} provider={provider} followPosition animationDuration={Math.max(150, 900 / speed)} routeSegments={routeSegments} />

        {!mapPosition.length && (
          <div className="pointer-events-none absolute inset-0 z-[900] flex items-center justify-center bg-bg-elevated/75 px-4 text-center text-sm text-text-muted">
            {loadingHistory ? 'در حال آماده‌سازی مسیر دستگاه…' : 'برای مشاهده مسیر، دستگاه و بازه زمانی را انتخاب و گزارش را اجرا کنید.'}
          </div>
        )}

        <div className="pointer-events-none absolute inset-x-0 top-0 z-[1001] flex items-start justify-between gap-2 p-2 sm:p-3">
          <div className="pointer-events-auto min-w-0 max-w-[70%] rounded-xl border border-white/30 bg-bg-elevated/95 px-3 py-2 shadow-lg backdrop-blur-md">
            <div data-latin-digits="true" className="truncate text-xs font-bold text-text-primary">{selectedDevice?.vehicle_plate || selectedDevice?.imei || metadata?.device?.imei || 'گزارش مسیر دستگاه'}</div>
            <div className="mt-0.5 truncate text-[10px] text-text-muted">{selectedDevice ? deviceLabel(selectedDevice) : 'دستگاهی انتخاب نشده'}{points.length ? ` · ${points.length.toLocaleString('fa-IR')} نقطه` : ''}</div>
          </div>
          <div className="pointer-events-auto flex shrink-0 gap-1.5">
            {points.length > 0 && (
              <button type="button" onClick={exportCsv} title="دریافت فایل CSV" aria-label="دریافت فایل CSV" className="flex h-9 w-9 items-center justify-center rounded-lg border border-white/30 bg-bg-elevated/95 text-text-secondary shadow-lg backdrop-blur-md hover:text-brand-500">
                <Download size={16} />
              </button>
            )}
          </div>
        </div>

        {currentPoint && (
          <div className="pointer-events-none absolute bottom-[6.4rem] left-2 z-[1001] max-w-[calc(100%-1rem)] rounded-xl border border-white/30 bg-bg-elevated/95 px-2.5 py-1.5 shadow-lg backdrop-blur-md sm:bottom-3 sm:left-3 sm:max-w-[min(42%,420px)]">
            <div className="mb-1 text-[10px] font-semibold text-text-muted">اطلاعات نقطه انتخاب‌شده</div>
            <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-text-primary">
              <span>سرعت: <b>{showValue(currentPoint.speed, ' km/h', 1)}</b></span>
              <span>زمان: <b>{formatDate(currentPoint.device_time)}</b></span>
              <span>GPS: <b>{currentPoint.gps_valid ? 'معتبر' : 'نامعتبر'}</b></span>
              <span>ماهواره: <b>{showValue(currentPoint.satellites, '', 0)}</b></span>
            </div>
          </div>
        )}

        <div className="absolute inset-x-2 bottom-2 z-[1002] rounded-xl border border-white/30 bg-bg-elevated/95 p-2.5 shadow-xl backdrop-blur-md sm:inset-x-auto sm:bottom-3 sm:right-3 sm:w-[min(43%,440px)] sm:p-3">
          <div className="mb-1.5 flex items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-1.5 text-[10px] text-text-muted">
              <span className="shrink-0 font-semibold text-text-primary">{points.length ? `${(pointIndex + 1).toLocaleString('fa-IR')} از ${points.length.toLocaleString('fa-IR')}` : 'بدون نقطه'}</span>
              <span className="truncate">{currentPoint ? formatDate(currentPoint.device_time) : loadingHistory ? 'در حال دریافت…' : 'آماده بازپخش'}</span>
            </div>
            <div className="flex shrink-0 items-center gap-1">
              <label className="flex items-center gap-1 text-[10px] text-text-muted">سرعت
                <select value={speed} onChange={(event) => setSpeed(Number(event.target.value))} className="rounded-md border border-border-base bg-bg-base px-1.5 py-1 text-[10px] text-text-primary">
                  <option value={0.5}>۰٫۵×</option><option value={1}>۱×</option><option value={2}>۲×</option><option value={4}>۴×</option>
                </select>
              </label>
              <button type="button" onClick={() => { setPointIndex(0); setPlaying(false); }} disabled={!points.length} title="ابتدای مسیر" aria-label="ابتدای مسیر" className="flex h-8 w-8 items-center justify-center rounded-md border border-border-base text-text-secondary disabled:opacity-40"><SkipBack size={13} /></button>
              <button type="button" onClick={() => moveBy(-1)} disabled={!points.length || pointIndex === 0} title="نقطه قبلی" aria-label="نقطه قبلی" className="flex h-8 w-8 items-center justify-center rounded-md border border-border-base text-text-secondary disabled:opacity-40"><ChevronLeft size={13} /></button>
              <button type="button" onClick={() => { if (pointIndex >= points.length - 1) { setPointIndex(0); setPlaying(true); } else setPlaying((value) => !value); }} disabled={points.length < 2} aria-label={isPlaying ? 'توقف بازپخش' : 'شروع بازپخش'} title={isPlaying ? 'توقف بازپخش' : 'شروع بازپخش'} className="flex h-8 min-w-10 items-center justify-center gap-1 rounded-md bg-brand-500 px-1.5 text-[11px] font-semibold text-white disabled:opacity-40">
                {isPlaying ? <span>توقف</span> : <><Play size={12} /><span>پخش</span></>}
              </button>
              <button type="button" onClick={() => moveBy(1)} disabled={!points.length || pointIndex >= points.length - 1} title="نقطه بعدی" aria-label="نقطه بعدی" className="flex h-8 w-8 items-center justify-center rounded-md border border-border-base text-text-secondary disabled:opacity-40"><ChevronRight size={13} /></button>
              <button type="button" onClick={() => { setPointIndex(Math.max(0, points.length - 1)); setPlaying(false); }} disabled={!points.length} title="انتهای مسیر" aria-label="انتهای مسیر" className="flex h-8 w-8 items-center justify-center rounded-md border border-border-base text-text-secondary disabled:opacity-40"><SkipForward size={13} /></button>
            </div>
          </div>
          <input aria-label="موقعیت در مسیر" type="range" min="0" max={Math.max(0, points.length - 1)} value={pointIndex} onChange={(event) => { setPlaying(false); setPointIndex(Number(event.target.value)); }} disabled={!points.length} className="block w-full accent-brand-500" style={{ backgroundSize: `${progress}% 100%` }} />
          <div className="mt-1.5 flex items-center justify-between gap-2 text-[9px] text-text-muted">
            <div className="flex flex-wrap gap-x-2 gap-y-0.5" aria-label="راهنمای رنگ مسیر بر اساس سرعت">
              {[['#2563EB','۰–۲۰'],['#16A34A','۲۰–۴۰'],['#EAB308','۴۰–۶۰'],['#F97316','۶۰–۸۰'],['#DC2626','۸۰+']].map(([color,label]) => <span key={label} className="inline-flex items-center gap-1"><span className="h-1 w-2.5 rounded-full" style={{ backgroundColor: color }} />{label}</span>)}
              <span>km/h</span>
            </div>
            <span className="hidden truncate sm:inline">{currentPoint?.matched_latitude != null && currentPoint?.matched_longitude != null ? 'مسیر منطبق با جاده' : currentPoint ? 'مختصات خام GPS' : 'رنگ مسیر بر اساس سرعت'}</span>
          </div>
        </div>
      </div>

      {advancedStats && (
        <section className="space-y-4 rounded-2xl border border-border-base bg-bg-elevated p-3 sm:p-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h3 className="text-base font-bold text-text-primary">تحلیل تکمیلی مسیر</h3>
              <p className="mt-1 text-xs leading-5 text-text-muted">خلاصه‌ای از پیام‌های ثبت‌شده دستگاه برای بررسی حرکت، توقف‌ها و وضعیت سوئیچ.</p>
            </div>
            <span className="rounded-lg bg-bg-base px-2.5 py-1.5 text-[10px] text-text-muted">برآورد بر اساس داده‌های موجود</span>
          </div>
          <div className="grid grid-cols-2 gap-2 lg:grid-cols-5">
            <div className="rounded-xl border border-border-base bg-bg-base p-3"><div className="text-[11px] text-text-muted">مسافت برآوردی</div><div className="mt-1 text-lg font-bold tabular-nums text-text-primary">{formatNumeric(reportStats?.distanceKm ?? 0, 2)} <span className="text-xs font-medium">کیلومتر</span></div><p className="mt-1 text-[10px] leading-4 text-text-muted">محاسبه‌شده از فاصله بین موقعیت‌های متوالی.</p></div>
            <div className="rounded-xl border border-border-base bg-bg-base p-3"><div className="text-[11px] text-text-muted">مدت حرکت برآوردی</div><div className="mt-1 text-base font-bold tabular-nums text-text-primary">{formatDuration(advancedStats.movingMs)}</div><p className="mt-1 text-[10px] leading-4 text-text-muted">بر اساس وضعیت حرکت یا سرعت ثبت‌شده.</p></div>
            <div className="rounded-xl border border-border-base bg-bg-base p-3"><div className="text-[11px] text-text-muted">مدت توقف برآوردی</div><div className="mt-1 text-base font-bold tabular-nums text-text-primary">{formatDuration(advancedStats.stoppedMs)}</div><p className="mt-1 text-[10px] leading-4 text-text-muted">بر اساس فاصله زمانی پیام‌های متوالی در وضعیت توقف.</p></div>
            <div className="rounded-xl border border-border-base bg-bg-base p-3"><div className="text-[11px] text-text-muted">شروع‌های حرکت</div><div className="mt-1 text-lg font-bold tabular-nums text-text-primary">{advancedStats.tripCount.toLocaleString('fa-IR')}</div><p className="mt-1 text-[10px] leading-4 text-text-muted">هر تغییر از توقف به حرکت، یک شروع شمرده می‌شود.</p></div>
            <div className="rounded-xl border border-border-base bg-bg-base p-3"><div className="text-[11px] text-text-muted">توقف‌های ۳ دقیقه‌ای و بیشتر</div><div className="mt-1 text-lg font-bold tabular-nums text-text-primary">{advancedStats.stops.length.toLocaleString('fa-IR')}</div><p className="mt-1 text-[10px] leading-4 text-text-muted">توقف‌های کوتاه‌تر در این شمارش نیستند.</p></div>
          </div>
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
            <div className="min-w-0 rounded-xl border border-border-base bg-bg-base p-3">
              <div className="flex flex-wrap items-start justify-between gap-2"><div><h4 className="text-sm font-semibold text-text-primary">سرعت در طول بازه</h4><p className="mt-1 text-[10px] leading-4 text-text-muted">نمونه‌های سرعت به ترتیب زمان نمایش داده شده‌اند؛ از ابتدای بازه در سمت راست تا انتهای آن در سمت چپ.</p></div><Gauge size={17} className="text-text-muted" /></div>
              {advancedStats.speedSampleCount > 0 ? (
                <>
                  <div className="mt-4 flex items-end gap-1"><div className="flex h-28 shrink-0 flex-col justify-between pb-1 text-[9px] tabular-nums text-text-muted"><span>{formatNumeric(advancedStats.maxSample, 0)}</span><span>۰</span></div><div className="flex h-28 min-w-0 flex-1 items-end gap-1 border-b border-r border-border-base px-1">{advancedStats.sampledSpeeds.map((value,index)=><div key={index} title={'نمونه '+(index+1)+': '+formatNumeric(value,1)+' کیلومتر بر ساعت'} className="min-w-0 flex-1 rounded-t-sm bg-brand-500/80" style={{height:String(Math.max(3,(value/advancedStats.maxSample)*100))+'%'}} />)}</div></div>
                  <div className="mt-1 flex justify-between pr-7 text-[9px] text-text-muted"><span>ابتدای بازه</span><span>انتهای بازه</span></div>
                  <div className="mt-3 grid grid-cols-2 gap-2">
                    <div className="rounded-lg bg-bg-elevated p-2"><div className="text-[10px] text-text-muted">میانگین سرعت پیام‌های ثبت‌شده</div><div className="mt-0.5 text-sm font-semibold text-text-primary">{reportStats?.averageSpeed == null ? 'ثبت نشده' : formatNumeric(reportStats.averageSpeed,1)+' km/h'}</div></div>
                    <div className="rounded-lg bg-bg-elevated p-2"><div className="text-[10px] text-text-muted">بیشترین سرعت ثبت‌شده</div><div className="mt-0.5 text-sm font-semibold text-text-primary">{reportStats?.maxSpeed == null ? 'ثبت نشده' : formatNumeric(reportStats.maxSpeed,1)+' km/h'}</div></div>
                  </div>
                  <p className="mt-2 text-[10px] leading-4 text-text-muted">میانگین، میانگین ساده پیام‌های دارای سرعت است و بر اساس مدت زمان وزن‌دهی نشده است. تعداد پیام‌های دارای سرعت: {advancedStats.speedSampleCount.toLocaleString('fa-IR')}.</p>
                </>
              ) : <p className="mt-4 rounded-lg bg-bg-elevated px-3 py-5 text-center text-xs text-text-muted">برای این بازه داده‌ای از سرعت دریافت نشده است؛ نمودار و میانگین سرعت قابل محاسبه نیست.</p>}
            </div>
            <div className="min-w-0 rounded-xl border border-border-base bg-bg-base p-3">
              <h4 className="text-sm font-semibold text-text-primary">زمان وضعیت سوئیچ</h4><p className="mt-1 text-[10px] leading-4 text-text-muted">مدت هر وضعیت از فاصله زمانی بین دو پیام متوالی برآورد می‌شود.</p>
              <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-3">
                <div className="rounded-lg border border-border-base p-2.5"><div className="text-[10px] text-text-muted">روشن</div><div className="mt-1 text-sm font-semibold text-text-primary">{formatDuration(advancedStats.ignitionOnMs)}</div></div>
                <div className="rounded-lg border border-border-base p-2.5"><div className="text-[10px] text-text-muted">خاموش</div><div className="mt-1 text-sm font-semibold text-text-primary">{formatDuration(advancedStats.ignitionOffMs)}</div></div>
                <div className="rounded-lg border border-warning/30 bg-warning/5 p-2.5"><div className="text-[10px] text-text-muted">نامشخص</div><div className="mt-1 text-sm font-semibold text-text-primary">{formatDuration(advancedStats.unknownIgnitionMs)}</div></div>
              </div>
              <p className="mt-2 text-[10px] leading-4 text-text-muted">نامشخص به معنی خاموش بودن سوئیچ نیست؛ یعنی دستگاه در آن فاصله وضعیت سوئیچ را گزارش نکرده است.</p>
              <div className="mt-4 border-t border-border-base pt-3"><h4 className="text-sm font-semibold text-text-primary">توقف‌های طولانی‌تر</h4><p className="mt-1 text-[10px] leading-4 text-text-muted">توقف‌های حداقل ۳ دقیقه، از طولانی‌ترین مورد مرتب شده‌اند.</p>
                {advancedStats.stops.length ? <div className="mt-2 max-h-48 overflow-auto"><table className="w-full text-[11px]"><thead><tr className="border-b border-border-base text-right text-text-muted"><th className="py-2 font-medium">شروع توقف</th><th className="py-2 font-medium">پایان توقف</th><th className="py-2 font-medium">مدت</th></tr></thead><tbody>{advancedStats.stops.map((stop,index)=><tr key={String(stop.start)+'-'+index} className="border-b border-border-base/60 last:border-0"><td className="py-2">{formatDate(stop.start)}</td><td className="py-2">{formatDate(stop.end)}</td><td className="py-2 font-semibold">{formatDuration(stop.duration)}</td></tr>)}</tbody></table></div> : <p className="mt-2 rounded-lg bg-bg-elevated px-3 py-4 text-center text-[11px] text-text-muted">در داده‌های این بازه توقف ۳ دقیقه‌ای یا بیشتر شناسایی نشد.</p>}
              </div>
            </div>
          </div>
          <div className="rounded-xl border border-border-base bg-bg-base p-3">
            <div className="flex items-center gap-2"><Activity size={16} className="text-text-muted" /><h4 className="text-sm font-semibold text-text-primary">کامل بودن داده‌های گزارش</h4></div>
            <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
              <div><div className="text-[10px] text-text-muted">پیام‌های مکانی</div><div className="mt-0.5 text-sm font-semibold text-text-primary">{points.length.toLocaleString('fa-IR')}</div></div>
              <div><div className="text-[10px] text-text-muted">پیام‌های دارای سرعت</div><div className="mt-0.5 text-sm font-semibold text-text-primary">{advancedStats.speedSampleCount.toLocaleString('fa-IR')}</div></div>
              <div><div className="text-[10px] text-text-muted">فاصله‌های بیش از ۱۰ دقیقه</div><div className="mt-0.5 text-sm font-semibold text-text-primary">{advancedStats.ignoredGapCount.toLocaleString('fa-IR')}</div></div>
              <div><div className="text-[10px] text-text-muted">مدت فاصله‌های کنارگذاشته‌شده</div><div className="mt-0.5 text-sm font-semibold text-text-primary">{formatDuration(advancedStats.ignoredGapMs)}</div></div>
            </div>
            <p className="mt-2 text-[10px] leading-5 text-text-muted">فاصله‌های زمانی نامعتبر یا بیش از ۱۰ دقیقه در محاسبه مدت حرکت و وضعیت سوئیچ وارد نمی‌شوند. فاصله‌های مکانی با سرعت محاسباتی بیش از ۱۸۰ کیلومتر بر ساعت نیز از مسافت برآوردی حذف می‌شوند. بنابراین اعداد این بخش تخمینی‌اند و ممکن است با کیلومترشمار خودرو یا گزارش‌های دیگر تفاوت داشته باشند.</p>
          </div>
        </section>
      )}

      {currentPoint && (
        <details className="group rounded-xl border border-border-base bg-bg-elevated">
          <summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-3 py-2.5 text-xs">
            <span className="flex min-w-0 flex-wrap items-center gap-2">
              <span className="font-semibold text-text-primary">جزئیات نقطه و تمام Attributes دریافتی</span>
              {hasUnmatchedCoordinates && (
                <span className="rounded-md bg-warning/10 px-2 py-0.5 text-[10px] font-normal text-text-primary">
                  برخی نقاط مختصات تطبیق‌یافته ندارند؛ مختصات خام GPS نمایش داده می‌شود
                </span>
              )}
            </span>
            <span className="shrink-0 text-[10px] text-text-muted">{(21 + Object.keys(attributes).length).toLocaleString('fa-IR')} مقدار · مشاهده / بستن</span>
          </summary>
          <div className="border-t border-border-base px-3 py-3">
            <div className="grid grid-cols-2 gap-x-5 gap-y-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-6">
              {[
                ['عرض جغرافیایی خام', showValue(currentPoint.latitude, '', 6)],
                ['طول جغرافیایی خام', showValue(currentPoint.longitude, '', 6)],
                ['عرض تطبیق‌یافته', showValue(currentPoint.matched_latitude, '', 6)],
                ['طول تطبیق‌یافته', showValue(currentPoint.matched_longitude, '', 6)],
                ['دقت GPS', showValue(currentPoint.accuracy, ' m', 1)],
                ['جهت حرکت', showValue(currentPoint.heading, '°', 0)],
                ['ارتفاع', showValue(currentPoint.altitude, ' m', 1)],
                ['ماهواره‌ها', showValue(currentPoint.satellites, '', 0)],
                ['وضعیت GPS', currentPoint.gps_valid ? 'معتبر' : 'نامعتبر'],
                ['حرکت', currentPoint.motion === true ? 'در حرکت' : currentPoint.motion === false ? 'متوقف' : '—'],
                ['سوئیچ', currentPoint.ignition === true ? 'روشن' : currentPoint.ignition === false ? 'خاموش' : '—'],
                ['ولتاژ باتری', showValue(currentPoint.battery_voltage, ' V')],
                ['ولتاژ', showValue(currentPoint.external_voltage, ' V'), 'external_voltage'],
                ['سیگنال', showValue(currentPoint.gsm_signal, '', 0), 'gsm_signal'],
                ['کیلومترشمار', showValue(currentPoint.odometer), 'odometer'],
                ['کارکرد', showValue(currentPoint.engine_hours), 'engine_hours'],
                ['سطح سوخت', showValue(currentPoint.fuel_level)],
                ['زمان دریافت سرور', formatDate(currentPoint.server_received_at)],
                ['منبع تطبیق', currentPoint.match_provider || '—'],
                ['زمان تطبیق', formatDate(currentPoint.matched_at)],
              ].map(([label, value, _key]) => (
                <div key={label} className="min-w-0 border-b border-border-base/70 pb-1.5">
                  <div className="text-[10px] text-text-muted"><AttributeLabel label={label} description={attributeDescriptions[_key]} tooltipId={`field-${label}`} activeTooltipId={activeAttributeTooltip} onToggle={setActiveAttributeTooltip} /></div>
                  <div data-latin-digits="true" className="mt-0.5 break-words text-xs font-medium text-text-primary">{value}</div>
                </div>
              ))}
              {Object.entries(attributes).map(([key, value]) => (
                <div key={`attribute-${key}`} className="min-w-0 border-b border-border-base/70 pb-1.5">
                  <div className="text-[10px] text-text-muted"><AttributeLabel label={formatAttributeLabel(key)} description={attributeDescriptions[key]} tooltipId={`attribute-${key}`} activeTooltipId={activeAttributeTooltip} onToggle={setActiveAttributeTooltip} /></div>
                  <div className="mt-0.5 break-words text-xs font-medium text-text-primary">{formatAttributeValue(value, key)}</div>
                </div>
              ))}
            </div>
          </div>
        </details>
      )}
    </section>
  );
}

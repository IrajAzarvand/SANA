// ═══════════════════════════════════════════════
// تبدیل شمسی ↔ میلادی — الگوریتم استاندارد
// بدون هیچ وابستگی خارجی
// ═══════════════════════════════════════════════

function div(a, b) { return ~~(a / b); }
function mod(a, b) { return a - ~~(a / b) * b; }

function g2d(gy, gm, gd) {
  let d = div((gy + div(gm - 8, 6) + 100100) * 1461, 4)
    + div(153 * mod(gm + 9, 12) + 2, 5) + gd - 34840408;
  d = d - div(div(gy + 100100 + div(gm - 8, 6), 100) * 3, 4) + 752;
  return d;
}

function d2g(jdn) {
  let j = 4 * jdn + 139361631;
  j = j + div(div(4 * jdn + 183187720, 146097) * 3, 4) * 4 - 3908;
  const i = div(mod(j, 1461), 4) * 5 + 308;
  const gd = div(mod(i, 153), 5) + 1;
  const gm = mod(div(i, 153), 12) + 1;
  const gy = div(j, 1461) - 100100 + div(8 - gm, 6);
  return { gy, gm, gd };
}

function jalCal(jy) {
  const breaks = [
    -61, 9, 38, 199, 426, 686, 756, 818, 1111, 1181, 1210,
    1635, 2060, 2097, 2192, 2262, 2324, 2394, 2456, 3178
  ];
  const bl = breaks.length;
  const gy = jy + 621;
  let leapJ = -14;
  let jp = breaks[0];
  let jm, jump, leap, leapG, march, n, i;

  if (jy < jp || jy >= breaks[bl - 1]) {
    throw new Error('Invalid Jalaali year ' + jy);
  }

  for (i = 1; i < bl; i += 1) {
    jm = breaks[i];
    jump = jm - jp;
    if (jy < jm) break;
    leapJ = leapJ + div(jump, 33) * 8 + div(mod(jump, 33), 4);
    jp = jm;
  }
  n = jy - jp;
  leapJ = leapJ + div(n, 33) * 8 + div(mod(n, 33) + 3, 4);
  if (mod(jump, 33) === 4 && jump - n === 4) leapJ += 1;
  leapG = div(gy, 4) - div((div(gy, 100) + 1) * 3, 4) - 150;
  march = 20 + leapJ - leapG;
  if (jump - n < 6) n = n - jump + div(jump + 4, 33) * 33;
  leap = mod(mod(n + 1, 33) - 1, 4);
  if (leap === -1) leap = 4;
  return { leap, gy, march };
}

function j2d(jy, jm, jd) {
  const r = jalCal(jy);
  return g2d(r.gy, 3, r.march) + (jm - 1) * 31 - div(jm, 7) * (jm - 7) + jd - 1;
}

function d2j(jdn) {
  const gy = d2g(jdn).gy;
  let jy = gy - 621;
  const r = jalCal(jy);
  const jdn1f = g2d(gy, 3, r.march);
  let jd, jm, k;
  k = jdn - jdn1f;
  if (k >= 0) {
    if (k <= 185) {
      jm = 1 + div(k, 31);
      jd = mod(k, 31) + 1;
      return { jy, jm, jd };
    } else {
      k -= 186;
    }
  } else {
    jy -= 1;
    k += 179;
    if (r.leap === 1) k += 1;
  }
  jm = 7 + div(k, 30);
  jd = mod(k, 30) + 1;
  return { jy, jm, jd };
}

// ═══════════════════════════════════════════════
// API عمومی
// ═══════════════════════════════════════════════

export function toJalaaliNum(gy, gm, gd) {
  return d2j(g2d(gy, gm, gd));
}

export function toGregorianNum(jy, jm, jd) {
  return d2g(j2d(jy, jm, jd));
}

export function isLeapJalaliYear(jy) {
  return jalCal(jy).leap === 0;
}

export function getJalaliMonthDays(jy, jm) {
  if (jm <= 6) return 31;
  if (jm <= 11) return 30;
  if (isLeapJalaliYear(jy)) return 30;
  return 29;
}

export function getJalaliMonthName(month) {
  const months = [
    'فروردین', 'اردیبهشت', 'خرداد',
    'تیر', 'مرداد', 'شهریور',
    'مهر', 'آبان', 'آذر',
    'دی', 'بهمن', 'اسفند'
  ];
  return months[month - 1] || '';
}

const TEHRAN_TIME_ZONE = 'Asia/Tehran';
function getTehranParts(value) {
  const instant = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(instant.getTime())) return null;
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: TEHRAN_TIME_ZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(instant);
  const values = Object.fromEntries(parts.map(({ type, value: part }) => [type, Number(part)]));
  return values.year && values.month && values.day
    ? values
    : null;
}

function isValidGregorianDate(year, month, day) {
  if (![year, month, day].every(Number.isInteger) || month < 1 || month > 12 || day < 1) return false;
  const date = new Date(Date.UTC(year, month - 1, day));
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day;
}

export function parseGregorianDate(value) {
  if (!value) return null;
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value;

  // Date-only API values are calendar dates, not UTC instants.
  const dateOnly = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value));
  if (dateOnly) {
    const [, year, month, day] = dateOnly.map((part, index) => index ? Number(part) : part);
    return isValidGregorianDate(year, month, day) ? new Date(year, month - 1, day) : null;
  }

  // Local date-time strings without an offset are calendar input drafts, not instants.
  const localDateTime = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/.exec(String(value));
  if (localDateTime) {
    const [, year, month, day, hour, minute, second = '0'] = localDateTime;
    const y = Number(year), m = Number(month), d = Number(day);
    const h = Number(hour), min = Number(minute), sec = Number(second);
    if (
      !isValidGregorianDate(y, m, d) ||
      !Number.isInteger(h) || h < 0 || h > 23 ||
      !Number.isInteger(min) || min < 0 || min > 59 ||
      !Number.isInteger(sec) || sec < 0 || sec > 59
    ) return null;
    const date = new Date(y, m - 1, d, h, min, sec);
    return date.getFullYear() === y && date.getMonth() === m - 1 &&
      date.getDate() === d && date.getHours() === h &&
      date.getMinutes() === min && date.getSeconds() === sec
      ? date
      : null;
  }

  // Instants are consistently interpreted in Tehran, regardless of browser timezone.
  const parts = getTehranParts(value);
  if (!parts) return null;
  return new Date(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second);
}

export function nextGregorianDate(value) {
  const date = parseGregorianDate(value);
  if (!date) return '';
  const next = new Date(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate() + 1));
  return `${next.getUTCFullYear()}-${String(next.getUTCMonth() + 1).padStart(2, '0')}-${String(next.getUTCDate()).padStart(2, '0')}`;
}

export function formatTehranDateTimeLocal(value) {
  const parts = getTehranParts(value);
  if (!parts) return '';
  const pad = (part) => String(part).padStart(2, '0');
  return `${parts.year}-${pad(parts.month)}-${pad(parts.day)}T${pad(parts.hour)}:${pad(parts.minute)}`;
}

export function tehranDateTimeToISOString(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(value || '');
  if (!match) return '';
  const [, year, month, day, hour, minute] = match.map((part, index) => index ? Number(part) : part);
  if (
    !isValidGregorianDate(year, month, day) ||
    !Number.isInteger(hour) || hour < 0 || hour > 23 ||
    !Number.isInteger(minute) || minute < 0 || minute > 59
  ) return '';
  const wallClockUtc = Date.UTC(year, month - 1, day, hour, minute);
  let instant = new Date(wallClockUtc - 210 * 60_000);

  // Resolve the IANA timezone offset for the selected date (including historical DST rules).
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const parts = getTehranParts(instant);
    if (!parts) return '';
    const tehranClockUtc = Date.UTC(
      parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second,
    );
    const offsetMinutes = (tehranClockUtc - instant.getTime()) / 60_000;
    instant = new Date(wallClockUtc - offsetMinutes * 60_000);
  }

  const resolved = getTehranParts(instant);
  if (
    !resolved ||
    resolved.year !== year || resolved.month !== month || resolved.day !== day ||
    resolved.hour !== hour || resolved.minute !== minute
  ) return '';
  return instant.toISOString();
}

export function toJalali(gregorianDate, separator = '/') {
  if (!gregorianDate) return '';
  try {
    let date;
    if (gregorianDate instanceof Date) {
      const parts = getTehranParts(gregorianDate);
      if (!parts) return '';
      date = new Date(parts.year, parts.month - 1, parts.day);
    } else {
      date = parseGregorianDate(gregorianDate);
    }
    if (!date) return '';
    const j = toJalaaliNum(date.getFullYear(), date.getMonth() + 1, date.getDate());
    const jy = j.jy;
    const jm = String(j.jm).padStart(2, '0');
    const jd = String(j.jd).padStart(2, '0');
    return toPersianDigits(`${jy}${separator}${jm}${separator}${jd}`);
  } catch {
    return '';
  }
}

export function formatJalaliDate(value, separator = '/') {
  const formatted = toJalali(value, separator);
  return formatted ? toPersianDigits(formatted) : '';
}

export function formatJalaliDateTime(value, separator = '/') {
  const parts = getTehranParts(value);
  if (!parts) return '';
  const j = toJalaaliNum(parts.year, parts.month, parts.day);
  const jalaliDate = toPersianDigits(`${j.jy}${separator}${String(j.jm).padStart(2, '0')}${separator}${String(j.jd).padStart(2, '0')}`);
  const time = new Intl.DateTimeFormat('fa-IR', {
    timeZone: 'UTC',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  }).format(new Date(Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second)));
  return `${jalaliDate}، ${time}`;
}

export function toGregorian(jalaliDate) {
  if (!jalaliDate) return '';
  try {
    const normalized = String(jalaliDate)
      .replace(/[۰-۹]/g, (digit) => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(digit)))
      .replace(/[٠-٩]/g, (digit) => String('٠١٢٣٤٥٦٧٨٩'.indexOf(digit)))
      .trim();
    const match = /^(\d{4})[/-](\d{1,2})[/-](\d{1,2})$/.exec(normalized);
    if (!match) return '';
    const [, jy, jm, jd] = match.map((part, index) => index ? Number(part) : part);
    if (!Number.isInteger(jy) || !Number.isInteger(jm) || !Number.isInteger(jd)) return '';
    if (jm < 1 || jm > 12 || jd < 1 || jd > getJalaliMonthDays(jy, jm)) return '';
    const g = toGregorianNum(jy, jm, jd);
    return `${g.gy}-${String(g.gm).padStart(2, '0')}-${String(g.gd).padStart(2, '0')}`;
  } catch {
    return '';
  }
}

export function todayJalali() {
  const today = getTehranParts(new Date());
  const j = toJalaaliNum(today.year, today.month, today.day);
  return { jy: j.jy, jm: j.jm, jd: j.jd };
}

export function todayGregorian() {
  const today = getTehranParts(new Date());
  return `${today.year}-${String(today.month).padStart(2, '0')}-${String(today.day).padStart(2, '0')}`;
}

export function toPersianDigits(input) {
  if (input === null || input === undefined) return '';
  const persianDigits = ['۰', '۱', '۲', '۳', '۴', '۵', '۶', '۷', '۸', '۹'];
  return String(input).replace(/\d/g, (d) => persianDigits[d]);
}

export const JALALI_WEEKDAYS = ['ش', 'ی', 'د', 'س', 'چ', 'پ', 'ج'];
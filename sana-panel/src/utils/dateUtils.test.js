import test from 'node:test';
import assert from 'node:assert/strict';

import {
  formatJalaliDateTime,
  formatTehranDateTimeLocal,
  nextGregorianDate,
  parseGregorianDate,
  tehranDateTimeToISOString,
  toGregorian,
  toJalali,
  todayGregorian,
} from './dateUtils.js';
import { calculateReportDistanceKm, calculateReportMovementStats, isReportPointMoving, sortReportHistoryPoints } from './reportMovementStats.js';

test('converts valid Jalali dates and accepts Persian digits', () => {
  assert.equal(toGregorian('۱۴۰۳/۰۱/۰۱'), '2024-03-20');
  assert.equal(toGregorian('1404/01/01'), '2025-03-21');
  assert.equal(toJalali('2024-03-20'), '۱۴۰۳/۰۱/۰۱');
});

test('rejects invalid Jalali month, day, leap day, and malformed values', () => {
  assert.equal(toGregorian('1405/13/01'), '');
  assert.equal(toGregorian('1405/00/01'), '');
  assert.equal(toGregorian('1405/07/32'), '');
  assert.equal(toGregorian('1404/12/30'), '');
  assert.equal(toGregorian('1405/01/01abc'), '');
  assert.equal(toGregorian('1405/07/31'), '');
});

test('accepts the last day of a leap Jalali year', () => {
  const leapYear = [1403, 1408, 1399].find((year) => toGregorian(`${year}/12/30`));
  assert.ok(leapYear);
  assert.match(toGregorian(`${leapYear}/12/30`), /^\d{4}-\d{2}-\d{2}$/);
});

test('calculates the next Gregorian calendar date without timezone drift', () => {
  assert.equal(nextGregorianDate('2026-03-20'), '2026-03-21');
  assert.equal(nextGregorianDate('2024-02-28'), '2024-02-29');
  assert.equal(nextGregorianDate('2026-02-30'), '');
});

test('rejects invalid Gregorian date-only values', () => {
  assert.equal(parseGregorianDate('2026-02-30'), null);
  assert.equal(parseGregorianDate('2026-13-01'), null);
  assert.equal(parseGregorianDate('2026-02-28')?.getDate(), 28);
  assert.equal(parseGregorianDate('2026-01-02T12:00:00')?.getDate(), 2);
  assert.equal(parseGregorianDate('2026-03-08T02:30:00'), null);
});

test('interprets instants and report date-time fields in Asia/Tehran', () => {
  const instant = '2026-01-01T21:00:00.000Z';
  assert.equal(formatTehranDateTimeLocal(instant), '2026-01-02T00:30');
  assert.equal(tehranDateTimeToISOString('2026-01-02T00:30'), instant);
  assert.match(formatJalaliDateTime(instant), /۱۴۰۴\/۱۰\/۱۲/);
  assert.equal(toJalali(new Date(instant)), '۱۴۰۴/۱۰/۱۲');
  assert.equal(tehranDateTimeToISOString('2021-07-01T12:00'), '2021-07-01T07:30:00.000Z');
});

test('rejects invalid Tehran local date-time values', () => {
  assert.equal(tehranDateTimeToISOString('2026-02-30T12:00'), '');
  assert.equal(tehranDateTimeToISOString('2026-01-01T24:00'), '');
  assert.equal(tehranDateTimeToISOString('2026-01-01T12:60'), '');
  assert.equal(tehranDateTimeToISOString('2026-01-01 12:00'), '');
});

test('todayGregorian uses the Tehran calendar date regardless of browser timezone', () => {
  const OriginalDate = globalThis.Date;
  class FixedDate extends OriginalDate {
    constructor(...args) {
      super(...(args.length ? args : ['2026-01-01T21:00:00.000Z']));
    }
  }
  globalThis.Date = FixedDate;
  try {
    assert.equal(todayGregorian(), '2026-01-02');
  } finally {
    globalThis.Date = OriginalDate;
  }
});

test('report movement treats a speed of at least 3 km/h as moving even when motion is false', () => {
  assert.equal(isReportPointMoving({ motion: false, speed: 3 }), true);
  assert.equal(isReportPointMoving({ motion: false, speed: 2.9 }), false);
  assert.equal(isReportPointMoving({ motion: true, speed: 0 }), true);
  assert.equal(isReportPointMoving({ motion: null, speed: null }), false);
});

test('report movement calculates moving and stopped intervals through the next sample', () => {
  const points = [
    { device_time: '2026-12-05T10:00:00Z', server_received_at: '2026-12-05T10:30:00Z', motion: false, speed: 0 },
    { device_time: '2026-12-05T10:02:00Z', server_received_at: '2026-12-05T10:00:00Z', motion: false, speed: 0 },
    { device_time: '2026-12-05T10:05:00Z', server_received_at: '2026-12-05T10:04:00Z', motion: false, speed: 0 },
    { device_time: '2026-12-05T10:06:00Z', server_received_at: '2026-12-05T10:02:00Z', motion: true, speed: 5 },
    { device_time: '2026-12-05T10:08:00Z', server_received_at: '2026-12-05T10:01:00Z', motion: false, speed: 0 },
  ];
  const stats = calculateReportMovementStats(points);
  assert.equal(stats.stoppedMs, 6 * 60 * 1000);
  assert.equal(stats.movingMs, 2 * 60 * 1000);
  assert.equal(stats.tripCount, 1);
  assert.equal(stats.stops.length, 1);
  assert.equal(stats.stops[0].duration, 6 * 60 * 1000);
  assert.equal(stats.stops[0].end, '2026-12-05T10:06:00Z');
});

test('report movement excludes long gaps and starts a new trip after the gap', () => {
  const points = [
    { device_time: '2026-12-05T10:00:00Z', server_received_at: '2026-12-05T10:00:00Z', motion: true, speed: 10 },
    { device_time: '2026-12-05T10:02:00Z', server_received_at: '2026-12-05T10:02:00Z', motion: true, speed: 10 },
    { device_time: '2026-12-05T10:20:00Z', server_received_at: '2026-12-05T10:20:00Z', motion: true, speed: 10 },
    { device_time: '2026-12-05T10:22:00Z', server_received_at: '2026-12-05T10:22:00Z', motion: false, speed: 0 },
    { device_time: '2026-12-05T10:24:00Z', server_received_at: '2026-12-05T10:24:00Z', motion: false, speed: 0 },
  ];
  const stats = calculateReportMovementStats(points);
  assert.equal(stats.movingMs, 4 * 60 * 1000);
  assert.equal(stats.stoppedMs, 2 * 60 * 1000);
  assert.equal(stats.ignoredGapCount, 1);
  assert.equal(stats.ignoredGapMs, 18 * 60 * 1000);
  assert.equal(stats.tripCount, 2);
});

test('report movement does not report a stop shorter than three minutes', () => {
  const points = [
    { device_time: '2026-12-05T10:00:00Z', server_received_at: '2026-12-05T10:00:00Z', motion: false, speed: 0 },
    { device_time: '2026-12-05T10:02:59Z', server_received_at: '2026-12-05T10:02:59Z', motion: true, speed: 4 },
  ];
  const stats = calculateReportMovementStats(points);
  assert.equal(stats.stoppedMs, 179000);
  assert.equal(stats.stops.length, 0);
});


test('GPS report playback sorts points by device fix time, not server receipt time', () => {
  const points = [
    { id: 2, device_time: '2026-12-05T10:02:00Z', server_received_at: '2026-12-05T10:01:00Z' },
    { id: 1, device_time: '2026-12-05T10:01:00Z', server_received_at: '2026-12-05T10:02:00Z' },
  ];

  assert.deepEqual(
    sortReportHistoryPoints(points).map((point) => point.id),
    [1, 2],
  );
});

test('GPS movement duration and stops use fix time when server receipt order differs', () => {
  const points = [
    { device_time: '2026-12-05T10:00:00Z', server_received_at: '2026-12-05T10:30:00Z', motion: false, speed: 0 },
    { device_time: '2026-12-05T10:04:00Z', server_received_at: '2026-12-05T10:00:00Z', motion: true, speed: 5 },
  ];

  const stats = calculateReportMovementStats(points);
  assert.equal(stats.stoppedMs, 4 * 60 * 1000);
  assert.equal(stats.stops[0].start, '2026-12-05T10:00:00Z');
  assert.equal(stats.stops[0].end, '2026-12-05T10:04:00Z');
});


test('invalid GPS break markers split movement intervals and trip counts', () => {
  const points = [
    { device_time: '2026-12-05T10:00:00Z', motion: true, speed: 12, gps_valid: true },
    { device_time: '2026-12-05T10:01:00Z', gps_valid: false },
    { device_time: '2026-12-05T10:02:00Z', motion: true, speed: 12, gps_valid: true },
  ];

  const stats = calculateReportMovementStats(points);
  assert.equal(stats.movingMs, 0);
  assert.equal(stats.stoppedMs, 0);
  assert.equal(stats.tripCount, 2);
});

test('distance estimation never bridges an invalid GPS break marker', () => {
  const points = [
    { device_time: '2026-12-05T10:00:00Z', latitude: 35, longitude: 51, gps_valid: true },
    { device_time: '2026-12-05T10:01:00Z', latitude: null, longitude: null, gps_valid: false },
    { device_time: '2026-12-05T10:02:00Z', latitude: 35.002, longitude: 51, gps_valid: true },
    { device_time: '2026-12-05T10:03:00Z', latitude: 35.003, longitude: 51, gps_valid: true },
  ];

  const distance = calculateReportDistanceKm(points);
  assert.ok(distance > 0.10 && distance < 0.12, `unexpected distance: ${distance}`);
});

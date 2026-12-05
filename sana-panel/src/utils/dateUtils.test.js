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
} from './dateUtils.js';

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

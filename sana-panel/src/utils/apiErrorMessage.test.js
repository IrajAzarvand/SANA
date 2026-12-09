import test from 'node:test';
import assert from 'node:assert/strict';
import { getApiErrorMessage, getApiErrorMessages } from './apiErrorMessage.js';

test('maps authorization and missing-resource responses to Persian messages', () => {
  assert.match(getApiErrorMessage({ response: { status: 403 } }), /دسترسی ندارید/);
  assert.match(getApiErrorMessage({ response: { status: 404 } }), /یافت نشد/);
});

test('maps expired sessions and rate limits to actionable messages', () => {
  assert.match(getApiErrorMessage({ response: { status: 401 } }), /نشست/);
  assert.match(getApiErrorMessage({ response: { status: 429 } }), /بیش از حد مجاز/);
});

test('maps server failures to a safe generic message', () => {
  assert.match(getApiErrorMessage({ response: { status: 503, data: { detail: 'database password leaked' } } }), /سرور با خطا/);
  assert.doesNotMatch(
    getApiErrorMessage({ response: { status: 503, data: { detail: 'database password leaked' } } }),
    /database password/,
  );
});

test('maps request timeouts and gateway timeouts', () => {
  assert.match(getApiErrorMessage({ code: 'ECONNABORTED', message: 'timeout exceeded' }), /زمان انتظار/);
  assert.match(getApiErrorMessage({ response: { status: 504 } }), /زمان انتظار/);
});

test('maps network failures when the server did not respond', () => {
  assert.match(getApiErrorMessage({ code: 'ERR_NETWORK' }), /ارتباط با سرور/);
  assert.match(getApiErrorMessage({ request: {} }), /ارتباط با سرور/);
});

test('extracts field validation messages from the standardized error envelope', () => {
  const error = {
    response: {
      status: 400,
      data: {
        detail: 'داده‌های ارسال‌شده معتبر نیست.',
        message: 'داده‌های ارسال‌شده معتبر نیست.',
        error_code: 'validation_error',
        email: ['نشانی ایمیل معتبر نیست.'],
      },
    },
  };
  assert.equal(getApiErrorMessage(error), 'نشانی ایمیل معتبر نیست.');
});

test('does not display validation metadata alongside duplicate username errors', () => {
  const error = {
    response: {
      status: 400,
      data: {
        error_code: 'validation_error',
        error_message: 'داده‌های ارسال‌شده معتبر نیست.',
        username: ['کاربر با این نام کاربری از قبل موجود است.'],
      },
    },
  };

  assert.deepEqual(getApiErrorMessages(error), [
    'username: کاربر با این نام کاربری از قبل موجود است.',
  ]);
  assert.doesNotMatch(getApiErrorMessages(error).join(' '), /validation_error|داده‌های ارسال‌شده معتبر نیست/);
});

test('supports legacy DRF field dictionaries and nested detail objects', () => {
  assert.equal(
    getApiErrorMessage({ response: { status: 400, data: { mobile: ['شماره همراه نامعتبر است.'] } } }),
    'شماره همراه نامعتبر است.',
  );
  assert.equal(
    getApiErrorMessage({ response: { data: { detail: { field: ['خطای اعتبارسنجی'] } } } }),
    'خطای اعتبارسنجی',
  );
});

test('uses a safe fallback for unknown errors and never stringifies objects', () => {
  assert.match(getApiErrorMessage(new Error('Internal stack detail')), /خطا در دریافت اطلاعات/);
  assert.doesNotMatch(
    getApiErrorMessage({ response: { data: { detail: { field: { nested: true } } } } }),
    /\[object Object\]/,
  );
});

test('returns all original field errors without treating metadata as form fields', () => {
  const error = {
    response: {
      status: 400,
      data: {
        error_code: 'validation_error',
        error_message: 'داده‌های ارسال‌شده معتبر نیست.',
        code: ['کد شرکت تکراری است.'],
        mobile: ['شماره همراه نامعتبر است.'],
        non_field_errors: ['اطلاعات با هم سازگار نیستند.'],
      },
    },
  };
  assert.deepEqual(getApiErrorMessages(error), [
    'code: کد شرکت تکراری است.',
    'mobile: شماره همراه نامعتبر است.',
    'اطلاعات با هم سازگار نیستند.',
  ]);
});

test('preserves non-field validation messages returned as a detail list', () => {
  const error = {
    response: {
      status: 400,
      data: {
        detail: ['بازه زمانی گزارش معتبر نیست.'],
        error_code: 'validation_error',
        error_message: 'داده‌های ارسال‌شده معتبر نیست.',
      },
    },
  };
  assert.equal(getApiErrorMessage(error), 'بازه زمانی گزارش معتبر نیست.');
});

test('shows only the explicitly recognized report-history pagination error', () => {
  const cursorError = Object.assign(
    new Error('نشانگر صفحه‌بندی تاریخچه تکراری است؛ دریافت گزارش متوقف شد.'),
    { code: 'REPORT_HISTORY_CURSOR_INVALID' },
  );
  assert.equal(getApiErrorMessage(cursorError), cursorError.message);
  assert.match(getApiErrorMessage(new Error('Internal stack detail')), /خطا در دریافت اطلاعات/);
});

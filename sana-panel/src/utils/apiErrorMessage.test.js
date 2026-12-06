import test from 'node:test';
import assert from 'node:assert/strict';
import { getApiErrorMessage } from './apiErrorMessage.js';

test('maps authorization and missing-resource responses to Persian messages', () => {
  assert.match(getApiErrorMessage({ response: { status: 403 } }), /دسترسی ندارید/);
  assert.match(getApiErrorMessage({ response: { status: 404 } }), /یافت نشد/);
});

test('maps expired sessions and rate limits to actionable messages', () => {
  assert.match(getApiErrorMessage({ response: { status: 401 } }), /نشست/);
  assert.match(getApiErrorMessage({ response: { status: 429 } }), /بیش از حد مجاز/);
});

test('maps server failures to a safe generic message', () => {
  assert.match(getApiErrorMessage({ response: { status: 503 } }), /سرور با خطا/);
});

test('maps request timeouts and gateway timeouts', () => {
  assert.match(getApiErrorMessage({ code: 'ECONNABORTED', message: 'timeout exceeded' }), /زمان انتظار/);
  assert.match(getApiErrorMessage({ response: { status: 504 } }), /زمان انتظار/);
});

test('maps network failures when the server did not respond', () => {
  assert.match(getApiErrorMessage({ code: 'ERR_NETWORK' }), /ارتباط با سرور/);
  assert.match(getApiErrorMessage({ request: {} }), /ارتباط با سرور/);
});

test('uses a server-provided string detail but never renders object payloads', () => {
  assert.equal(getApiErrorMessage({ response: { data: { detail: 'خطای اعتبارسنجی' } } }), 'خطای اعتبارسنجی');
  assert.match(getApiErrorMessage({ response: { data: { detail: { field: ['invalid'] } } } }), /خطا در دریافت اطلاعات/);
});

test('uses a safe fallback for unknown errors', () => {
  assert.match(getApiErrorMessage(new Error('Internal stack detail')), /خطا در دریافت اطلاعات/);
});

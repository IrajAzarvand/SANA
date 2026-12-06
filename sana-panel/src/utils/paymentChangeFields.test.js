import test from 'node:test';
import assert from 'node:assert/strict';
import {
  formatPaymentChangeFieldValue,
  paymentChangeDateFields,
  paymentChangeFieldLabels,
} from './paymentChangeFields.js';

test('payment history fields have Persian labels', () => {
  assert.equal(paymentChangeFieldLabels.amount, 'مبلغ پرداخت');
  assert.equal(paymentChangeFieldLabels.description, 'توضیحات پرداخت');
  assert.equal(paymentChangeFieldLabels.received_at, 'تاریخ پرداخت');
});

test('payment received date is formatted using the Jalali date formatter', () => {
  const formatDate = (value) => `شمسی:${value}`;
  assert.equal(
    formatPaymentChangeFieldValue('2026-12-06', 'received_at', formatDate),
    'شمسی:2026-12-06',
  );
  assert.ok(paymentChangeDateFields.has('received_at'));
});

test('payment history formatter safely handles empty values and non-date fields', () => {
  const formatDate = () => {
    throw new Error('date formatter must not run for amount');
  };
  assert.equal(formatPaymentChangeFieldValue(null, 'received_at', formatDate), '—');
  assert.equal(formatPaymentChangeFieldValue(125000, 'amount', formatDate), '125000');
});

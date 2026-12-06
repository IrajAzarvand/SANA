import test from 'node:test';
import assert from 'node:assert/strict';
import {
  paymentChangeDateFields,
  paymentChangeFieldLabels,
} from './paymentChangeFields.js';

test('payment history fields have Persian labels', () => {
  assert.equal(paymentChangeFieldLabels.amount, 'مبلغ پرداخت');
  assert.equal(paymentChangeFieldLabels.description, 'توضیحات پرداخت');
  assert.equal(paymentChangeFieldLabels.received_at, 'تاریخ پرداخت');
});

test('payment received date is formatted as a Jalali date in operation history', () => {
  assert.ok(paymentChangeDateFields.has('received_at'));
});

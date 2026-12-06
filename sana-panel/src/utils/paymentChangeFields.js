export const paymentChangeFieldLabels = Object.freeze({
  amount: 'مبلغ پرداخت',
  description: 'توضیحات پرداخت',
  received_at: 'تاریخ پرداخت',
});

export const paymentChangeDateFields = new Set(['received_at']);

export function formatPaymentChangeFieldValue(value, fieldName, formatDate) {
  if (value === null || value === undefined || value === '') return '—';
  if (!paymentChangeDateFields.has(fieldName)) return String(value);
  return formatDate(value) || String(value);
}

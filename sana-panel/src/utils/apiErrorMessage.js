function firstMessage(value, depth = 0) {
  if (depth > 6 || value == null) return null;
  if (typeof value === 'string') {
    const message = value.trim();
    return message || null;
  }
  if (Array.isArray(value)) {
    for (const item of value) {
      const message = firstMessage(item, depth + 1);
      if (message) return message;
    }
    return null;
  }
  if (typeof value !== 'object') return null;

  const preferredKeys = ['detail', 'message', 'non_field_errors', 'errors'];
  for (const key of preferredKeys) {
    if (Object.prototype.hasOwnProperty.call(value, key)) {
      const message = firstMessage(value[key], depth + 1);
      if (message) return message;
    }
  }

  for (const [key, nestedValue] of Object.entries(value)) {
    if (['error_code', 'status', 'request_id', 'type'].includes(key)) continue;
    const message = firstMessage(nestedValue, depth + 1);
    if (message) return message;
  }
  return null;
}

function validationMessage(data) {
  if (!data || typeof data !== 'object') return null;

  // Prefer field-level errors over the generic validation summary added by
  // the backend handler. Legacy DRF field dictionaries are supported too.
  const explicitErrors = firstMessage(data.errors);
  if (explicitErrors) return explicitErrors;

  const fieldPayload = Object.fromEntries(
    Object.entries(data).filter(([key]) => ![
      'detail', 'message', 'error_code', 'error_message', 'status', 'request_id', 'type',
    ].includes(key)),
  );
  return firstMessage(fieldPayload)
    || firstMessage(data.detail)
    || firstMessage(data.error_message)
    || firstMessage(data.message);
}

export function getApiErrorMessage(error) {
  const status = error?.response?.status;
  const data = error?.response?.data;

  if (error?.code === 'REPORT_HISTORY_CURSOR_INVALID') {
    return error.message || 'صفحه‌بندی تاریخچه مسیر نامعتبر است؛ دریافت گزارش متوقف شد.';
  }
  if (status === 401 || status === 403) {
    return status === 403
      ? 'شما به این بخش دسترسی ندارید'
      : 'نشست شما معتبر نیست؛ لطفاً دوباره وارد شوید';
  }
  if (status === 404) return 'اطلاعات مورد نظر یافت نشد';
  if (status === 408 || status === 504) return 'زمان انتظار برای پاسخ سرور به پایان رسید';
  if (status === 429) return 'تعداد درخواست‌ها بیش از حد مجاز است؛ کمی بعد دوباره تلاش کنید';
  if (typeof status === 'number' && status >= 500) {
    // Never expose internal exception messages or infrastructure details.
    return 'سرور با خطا مواجه شد؛ لطفاً کمی بعد دوباره تلاش کنید';
  }

  if (
    error?.code === 'ECONNABORTED'
    || error?.code === 'ETIMEDOUT'
    || /timeout/i.test(error?.message || '')
  ) {
    return 'زمان انتظار برای برقراری ارتباط به پایان رسید';
  }
  if (
    error?.code === 'ERR_NETWORK'
    || (!error?.response && Boolean(error?.request))
    || /network error/i.test(error?.message || '')
  ) {
    return 'ارتباط با سرور برقرار نشد؛ اتصال شبکه را بررسی کنید';
  }

  const message = status === 400
    ? validationMessage(data)
    : firstMessage(data?.error_message) || firstMessage(data?.detail) || firstMessage(data?.message) || firstMessage(data?.errors);
  if (message) return message;

  return 'خطا در دریافت اطلاعات؛ لطفاً دوباره تلاش کنید';
}

function collectFieldMessages(value, field = '', depth = 0) {
  if (depth > 6 || value == null) return [];
  if (typeof value === 'string') {
    const message = value.trim();
    if (!message) return [];
    return [field && field !== 'non_field_errors' ? `${field}: ${message}` : message];
  }
  if (Array.isArray(value)) {
    return value.flatMap((item) => collectFieldMessages(item, field, depth + 1));
  }
  if (typeof value !== 'object') return [];

  return Object.entries(value).flatMap(([key, nestedValue]) => {
    if (['detail', 'message', 'error_code', 'error_message', 'status', 'request_id', 'type'].includes(key)) {
      return [];
    }
    const nextField = key === 'non_field_errors'
      ? ''
      : field ? `${field}.${key}` : key;
    return collectFieldMessages(nestedValue, nextField, depth + 1);
  });
}

export function getApiErrorMessages(error) {
  const status = error?.response?.status;
  const data = error?.response?.data;

  if (status !== 400 || !data || typeof data !== 'object') {
    return [getApiErrorMessage(error)];
  }

  const fieldErrors = data.errors ?? data;
  const messages = collectFieldMessages(fieldErrors);
  return messages.length ? messages : [getApiErrorMessage(error)];
}

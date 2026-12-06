export function getApiErrorMessage(error) {
  const status = error?.response?.status;

  if (status === 401 || status === 403) {
    return status === 403
      ? 'شما به این بخش دسترسی ندارید'
      : 'نشست شما معتبر نیست؛ لطفاً دوباره وارد شوید';
  }
  if (status === 404) return 'اطلاعات مورد نظر یافت نشد';
  if (status === 408 || status === 504) return 'زمان انتظار برای پاسخ سرور به پایان رسید';
  if (status === 429) return 'تعداد درخواست‌ها بیش از حد مجاز است؛ کمی بعد دوباره تلاش کنید';
  if (typeof status === 'number' && status >= 500) {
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

  const detail = error?.response?.data?.detail;
  if (typeof detail === 'string' && detail.trim()) return detail;

  return 'خطا در دریافت اطلاعات؛ لطفاً دوباره تلاش کنید';
}

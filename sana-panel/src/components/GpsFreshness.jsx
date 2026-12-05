import { formatJalaliDateTime } from '../utils/dateUtils';

export default function GpsFreshness({ status, className = '' }) {
  if (!status?.available) return null;

  if (!status.total) {
    return <p className={className}>دستگاه دارای دسترسی معتبر برای دریافت موقعیت وجود ندارد.</p>;
  }

  if (!status.last_position_at) {
    return <p className={className}>هنوز موقعیتی از دستگاه‌های مجاز دریافت نشده است.</p>;
  }

  const timestamp = new Date(status.last_position_at).getTime();
  if (!Number.isFinite(timestamp)) {
    return <p className={className}>زمان آخرین دریافت موقعیت معتبر نیست.</p>;
  }

  const age = status.last_position_age_seconds;
  const fresh = Number.isFinite(age) && age >= 0 && age <= 5 * 60;
  const freshnessClassName = fresh ? className : `${className} text-warning`;

  return (
    <p className={freshnessClassName}>
      آخرین دریافت موقعیت: {formatJalaliDateTime(status.last_position_at)}
      {' — '}
      {fresh ? 'در پنج دقیقه اخیر' : 'قدیمی‌تر از پنج دقیقه'}
    </p>
  );
}

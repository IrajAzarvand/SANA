export function buildUnifiedNotificationPage({
  business = [],
  gps = [],
  announcements = [],
  category = 'all',
  page = 1,
  pageSize = 10,
}) {
  const merged = [...business, ...gps, ...announcements].sort((a, b) => {
    const timeA = new Date(a.created_at || a.event_time || 0).getTime() || 0;
    const timeB = new Date(b.created_at || b.event_time || 0).getTime() || 0;
    return timeB - timeA;
  });
  const visible = category === 'all'
    ? merged
    : merged.filter((item) => item.category === category);
  const start = (Math.max(1, page) - 1) * pageSize;
  return visible.slice(start, start + pageSize);
}

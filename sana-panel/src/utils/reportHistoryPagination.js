export function rememberReportHistoryCursor(cursor, seenCursors) {
  if (!cursor) return false;

  const fixTime = typeof cursor.cursor_fix_time === 'string'
    ? cursor.cursor_fix_time.trim()
    : '';
  const positionId = cursor.cursor_id;

  if (!fixTime || positionId === null || positionId === undefined || String(positionId).trim() === '') {
    throw new Error('نشانگر صفحه‌بندی تاریخچه از سرویس Traccar نامعتبر است.');
  }

  const key = JSON.stringify([fixTime, String(positionId)]);
  if (seenCursors.has(key)) {
    throw new Error('نشانگر صفحه‌بندی تاریخچه تکراری است؛ دریافت گزارش متوقف شد.');
  }

  seenCursors.add(key);
  return true;
}

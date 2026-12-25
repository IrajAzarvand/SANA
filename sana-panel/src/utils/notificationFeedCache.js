export function updateNotificationFeedResult(feedResult, updateItem, { resetUnreadCounts = false, unreadDelta: unreadDeltaOverride = null } = {}) {
  if (feedResult?.status !== 'fulfilled') return feedResult;

  const value = feedResult.value || {};
  const items = Array.isArray(value.results) ? value.results : [];
  let unreadDelta = 0;
  const results = items.map((item) => {
    const nextItem = updateItem(item);
    const wasUnread = item.is_read === false || item.status === 'unread';
    const isUnread = nextItem.is_read === false || nextItem.status === 'unread';
    if (wasUnread && !isUnread) unreadDelta += 1;
    return nextItem;
  });

  const counts = value.counts && typeof value.counts === 'object'
    ? { ...value.counts }
    : null;
  const effectiveUnreadDelta = Number.isInteger(unreadDeltaOverride)
    ? Math.max(0, unreadDeltaOverride)
    : unreadDelta;
  if (counts && resetUnreadCounts) {
    for (const key of ['unread_total', 'unread', 'unread_count']) {
      if (Object.prototype.hasOwnProperty.call(counts, key)) counts[key] = 0;
    }
  } else if (counts && effectiveUnreadDelta > 0) {
    for (const key of ['unread_total', 'unread', 'unread_count']) {
      if (Number.isFinite(Number(counts[key]))) {
        counts[key] = Math.max(0, Number(counts[key]) - effectiveUnreadDelta);
      }
    }
  }

  return {
    ...feedResult,
    value: {
      ...value,
      results,
      ...(counts ? { counts } : {}),
    },
  };
}

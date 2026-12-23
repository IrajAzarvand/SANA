/**
 * Validate an assignment window against its contract window.
 * ISO date strings are lexicographically sortable.
 */
export function isValidContractDeviceDateRange(startDate, endDate, contractStart, contractEnd) {
  return Boolean(
    startDate && endDate && contractStart && contractEnd
    && startDate >= contractStart
    && endDate <= contractEnd
    && startDate <= endDate
  );
}

/**
 * Build a de-duplicated batch of contract-device assignments.
 * IDs already staged in the form are excluded to prevent duplicate links.
 */
export function buildContractDeviceBatch(deviceIds, start_date, end_date, excludedIds = []) {
  if (!Array.isArray(deviceIds)) return [];
  const excluded = new Set(excludedIds.map((id) => Number(id)));
  const seen = new Set();
  return deviceIds
    .map((id) => Number(id))
    .filter((id) => {
      if (!Number.isSafeInteger(id) || id <= 0 || excluded.has(id) || seen.has(id)) return false;
      seen.add(id);
      return true;
    })
    .map((device_id) => ({ device_id, start_date, end_date }));
}

/**
 * Return only a real device ID for the contract-edit removal payload.
 * UI callbacks may receive browser event objects; those must never enter API JSON.
 */
export function getContractEditRemoveDeviceIds(deviceIdToRemove) {
  return Number.isSafeInteger(deviceIdToRemove) && deviceIdToRemove > 0
    ? [deviceIdToRemove]
    : [];
}

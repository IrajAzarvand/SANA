/**
 * Return only a real device ID for the contract-edit removal payload.
 * UI callbacks may receive browser event objects; those must never enter API JSON.
 */
export function getContractEditRemoveDeviceIds(deviceIdToRemove) {
  return Number.isSafeInteger(deviceIdToRemove) && deviceIdToRemove > 0
    ? [deviceIdToRemove]
    : [];
}

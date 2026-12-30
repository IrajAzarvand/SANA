import apiClient, { getAuthToken } from '../client';
import { updateNotificationFeedResult } from '../../utils/notificationFeedCache';

export const vehiclesAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/vehicles/', { params });
    return response.data;
  },
  get: async (id) => {
    const response = await apiClient.get(`/vehicles/${id}/`);
    return response.data;
  },
  create: async (data) => {
    const response = await apiClient.post('/vehicles/', data);
    return response.data;
  },
  update: async (id, data) => {
    const response = await apiClient.put(`/vehicles/${id}/`, data);
    return response.data;
  },
  archive: async (id, confirmPlate) => {
    const response = await apiClient.post(`/vehicles/${id}/archive/`, { confirm_plate: confirmPlate });
    return response.data;
  },
  restore: async (id) => {
    const response = await apiClient.post(`/vehicles/${id}/restore/`);
    return response.data;
  },
  deviceAssignment: async (id) => {
    const response = await apiClient.get(`/vehicles/${id}/device-assignment/`);
    return response.data;
  },
  assignDevice: async (id, data) => {
    const response = await apiClient.post(`/vehicles/${id}/device-assignment/`, data);
    return response.data;
  },
};

export const deviceLifecycleAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/device-lifecycle-events/', { params });
    return response.data;
  },
};


export const deviceOwnershipHistoryAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/device-ownership-history/', { params });
    return response.data;
  },
};

export const deviceCustomerAccessHistoryAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/device-customer-access-history/', { params });
    return response.data;
  },
};

export const deviceModelsAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/device-models/', { params });
    return response.data;
  },
};

export const alertsAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/devices/alerts/', { params });
    return response.data;
  },
  preferences: async () => {
    const response = await apiClient.get('/devices/alert-preferences/');
    return response.data;
  },
  updatePreferences: async (data) => {
    const response = await apiClient.put('/devices/alert-preferences/', data);
    return response.data;
  },
  updateStatus: async ({ deviceId, eventId, status }) => {
    const response = await apiClient.post('/devices/alerts/', {
      device_id: deviceId,
      event_id: eventId,
      status,
    });
    return response.data;
  },
  markAllRead: async () => {
    const response = await apiClient.post('/devices/alerts/', { mark_all: true });
    return response.data;
  },
};

export const devicesAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/devices/', { params });
    return response.data;
  },
  get: async (id) => {
    const response = await apiClient.get(`/devices/${id}/`);
    return response.data;
  },
  create: async (data) => {
    const response = await apiClient.post('/devices/', data);
    return response.data;
  },
  update: async (id, data) => {
    const response = await apiClient.put(`/devices/${id}/`, data);
    return response.data;
  },
  archive: async (id, confirmImei) => {
    const response = await apiClient.post(`/devices/${id}/archive/`, { confirm_imei: confirmImei });
    return response.data;
  },
  restore: async (id) => {
    const response = await apiClient.post(`/devices/${id}/restore/`);
    return response.data;
  },
  vehicleAssignment: async (id) => {
    const response = await apiClient.get(`/devices/${id}/vehicle-assignment/`);
    return response.data;
  },
  assignVehicle: async (id, data) => {
    const response = await apiClient.post(`/devices/${id}/vehicle-assignment/`, data);
    return response.data;
  },
  mapPositions: async () => {
    const response = await apiClient.get('/devices/map-positions/');
    return response.data;
  },
  assignBranch: async (id, data) => {
    const response = await apiClient.post(`/devices/${id}/assign-branch/`, data);
    return response.data;
  },
  changeBranch: async (id, data) => {
    const response = await apiClient.post(`/devices/${id}/change-branch/`, data);
    return response.data;
  },
};

export const driversAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/drivers/', { params });
    return response.data;
  },
  get: async (id) => {
    const response = await apiClient.get(`/drivers/${id}/`);
    return response.data;
  },
  create: async (data) => {
    const response = await apiClient.post('/drivers/', data);
    return response.data;
  },
  update: async (id, data) => {
    const response = await apiClient.put(`/drivers/${id}/`, data);
    return response.data;
  },
  archive: async (id, confirmName) => {
    const response = await apiClient.post(`/drivers/${id}/archive/`, { confirm_name: confirmName });
    return response.data;
  },
  restore: async (id) => {
    const response = await apiClient.post(`/drivers/${id}/restore/`);
    return response.data;
  },
};

export const driverVehicleAssignmentsAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/driver-vehicle-assignments/', { params });
    return response.data;
  },
  get: async (id) => {
    const response = await apiClient.get(`/driver-vehicle-assignments/${id}/`);
    return response.data;
  },
  create: async (data) => {
    const response = await apiClient.post('/driver-vehicle-assignments/', data);
    return response.data;
  },
  update: async (id, data) => {
    const response = await apiClient.patch(`/driver-vehicle-assignments/${id}/`, data);
    return response.data;
  },
};

export const vehicleTypesAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/vehicle-types/', { params });
    return response.data;
  },
  archive: async (id) => {
    const response = await apiClient.post(`/vehicle-types/${id}/archive/`);
    return response.data;
  },
  restore: async (id) => {
    const response = await apiClient.post(`/vehicle-types/${id}/restore/`);
    return response.data;
  },
};

export const usersAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/users/', { params });
    return response.data;
  },
  checkUsername: async (username) => {
    const response = await apiClient.get('/users/username-availability/', {
      params: { username },
    });
    return response.data;
  },
  get: async (id) => {
    const response = await apiClient.get(`/users/${id}/`);
    return response.data;
  },
  create: async (data) => {
    const response = await apiClient.post('/users/', data);
    return response.data;
  },
  update: async (id, data) => {
    const response = await apiClient.patch(`/users/${id}/`, data);
    return response.data;
  },
  archive: async (id) => {
    const response = await apiClient.post(`/users/${id}/archive/`);
    return response.data;
  },
  restore: async (id) => {
    const response = await apiClient.post(`/users/${id}/restore/`);
    return response.data;
  },
  setMapMatchingPermission: async (id, enabled) => {
    const response = await apiClient.post(`/users/${id}/map-matching-permission/`, { enabled });
    return response.data;
  },
};


export const deviceReplacementAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/device-replacement-relations/', { params });
    return response.data;
  },
};


export const deviceOperationsAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/device-operations/', { params });
    return response.data;
  },
  create: async (data) => {
    const response = await apiClient.post('/device-operations/', data);
    return response.data;
  },
};

export const announcementsAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/users/announcements/', { params });
    return response.data;
  },
  markRead: async (announcementId) => {
    const response = await apiClient.post('/users/announcements/', {
      announcement_id: announcementId,
      status: 'read',
    });
    return response.data;
  },
  markAllRead: async () => {
    const response = await apiClient.post('/users/announcements/', { mark_all: true });
    return response.data;
  },
  publish: async (data) => {
    const response = await apiClient.post('/users/announcements/', data);
    invalidateNotificationCache();
    return response.data;
  },
};

export const panelNotificationsAPI = {
  list: async (params = {}) => {
    const response = await apiClient.get('/users/notifications/', { params });
    return response.data;
  },
  markRead: async (eventKey) => {
    const response = await apiClient.post('/users/notifications/', { event_key: eventKey });
    return response.data;
  },
  markAllRead: async () => {
    const response = await apiClient.post('/users/notifications/', { mark_all: true });
    return response.data;
  },
};

// All notification surfaces share one request/cache so the bell and inbox
// cannot independently exhaust the per-user alert throttle.
const NOTIFICATION_CACHE_TTL_MS = 11000;
let notificationCache = null;
let notificationCacheAt = 0;
let notificationCacheToken = null;
let notificationCacheGeneration = 0;
let notificationRequest = null;
const notificationPageCache = new Map();
const notificationPageRequests = new Map();

function invalidateNotificationCache() {
  // A list request started before a read/resolve action must not repopulate
  // the cache with its stale response after the mutation has completed.
  notificationCacheGeneration += 1;
  notificationCacheAt = 0;
  notificationRequest = null;
  notificationPageCache.clear();
  notificationPageRequests.clear();
}

const notificationFeedIndexes = {
  businessResult: 0,
  gpsResult: 1,
  announcementResult: 2,
};

function updateCachedNotificationFeed(feedName, updater, options) {
  if (notificationCache?.[feedName]) {
    notificationCache = {
      ...notificationCache,
      [feedName]: updateNotificationFeedResult(notificationCache[feedName], updater, options),
    };
    notificationCacheAt = Date.now();
  }

  const feedIndex = notificationFeedIndexes[feedName];
  if (feedIndex === undefined) return;

  for (const [key, cached] of notificationPageCache) {
    if (!Array.isArray(cached.value) || !cached.value[feedIndex]) continue;
    const value = [...cached.value];
    value[feedIndex] = updateNotificationFeedResult(value[feedIndex], updater, options);
    notificationPageCache.set(key, { ...cached, value, at: Date.now() });
  }
}

function setCachedFeedRead(feedName, predicate, options) {
  updateCachedNotificationFeed(feedName, (item) => (
    predicate(item)
      ? { ...item, is_read: true, status: item.status === 'unread' ? 'read' : item.status }
      : item
  ), options);
}

function invalidatePendingNotificationRequests() {
  // Retain the now-updated caches; only detach reads that started before the
  // workflow mutation so they cannot overwrite the newer local state.
  notificationCacheGeneration += 1;
  notificationRequest = null;
  notificationPageRequests.clear();
}

// Shared notification client: source feeds remain separate, workflow actions are centralized.
export const notificationsAPI = {
  list: async () => {
    const token = getAuthToken();
    if (token !== notificationCacheToken) {
      notificationCache = null;
      invalidateNotificationCache();
      notificationCacheToken = token;
    }

    if (notificationRequest) return notificationRequest;
    if (notificationCache && Date.now() - notificationCacheAt < NOTIFICATION_CACHE_TTL_MS) {
      if (
        notificationCache.businessResult.status === 'rejected'
        && notificationCache.gpsResult.status === 'rejected'
        && notificationCache.announcementResult?.status === 'rejected'
      ) {
        throw new Error('notification feeds unavailable');
      }
      return notificationCache;
    }

    notificationCacheAt = Date.now();
    const requestGeneration = notificationCacheGeneration;
    const request = (async () => {
      const [businessResult, gpsResult, announcementResult] = await Promise.allSettled([
        panelNotificationsAPI.list(),
        alertsAPI.list(),
        announcementsAPI.list(),
      ]);
      const result = { businessResult, gpsResult, announcementResult };
      if (getAuthToken() !== token || notificationCacheGeneration !== requestGeneration) {
        // A workflow mutation or account switch raced this read. Retry so
        // callers never render the pre-mutation snapshot as the latest state.
        return notificationsAPI.list();
      }
      notificationCache = result;
      notificationCacheAt = Date.now();
      if (
        businessResult.status === 'rejected'
        && gpsResult.status === 'rejected'
        && announcementResult.status === 'rejected'
      ) {
        throw new Error('notification feeds unavailable');
      }
      return result;
    })().finally(() => {
      if (notificationCacheToken === token && notificationCacheGeneration === requestGeneration) {
        notificationRequest = null;
      }
    });
    notificationRequest = request;
    return request;
  },
  listPage: async ({ page = 1, page_size = 10 } = {}) => {
    const token = getAuthToken();
    if (token !== notificationCacheToken) {
      notificationCache = null;
      invalidateNotificationCache();
      notificationCacheToken = token;
    }

    const normalizedPage = Math.max(1, Number(page) || 1);
    const normalizedPageSize = Math.min(100, Math.max(1, Number(page_size) || 10));
    const key = `${token || ''}:${normalizedPage}:${normalizedPageSize}`;
    const cached = notificationPageCache.get(key);
    if (cached && Date.now() - cached.at < NOTIFICATION_CACHE_TTL_MS) {
      return cached.value;
    }
    if (notificationPageRequests.has(key)) {
      return notificationPageRequests.get(key);
    }

    const requestGeneration = notificationCacheGeneration;
    const params = { page: normalizedPage, page_size: normalizedPageSize };
    const request = Promise.allSettled([
      panelNotificationsAPI.list(params),
      alertsAPI.list(params),
      announcementsAPI.list(params),
    ]).then((results) => {
      if (getAuthToken() !== token || notificationCacheGeneration !== requestGeneration) {
        // Remove only this request's entry; a newer request may already
        // have replaced it after a cache invalidation.
        if (notificationPageRequests.get(key) === request) {
          notificationPageRequests.delete(key);
        }
        return notificationsAPI.listPage(params);
      }
      notificationPageCache.set(key, { value: results, at: Date.now() });
      return results;
    }).finally(() => {
      if (notificationPageRequests.get(key) === request) {
        notificationPageRequests.delete(key);
      }
    });
    notificationPageRequests.set(key, request);
    return request;
  },
  markRead: async ({ isGps, isAnnouncement, eventKey, announcementId, deviceId, eventId }) => {
    const result = isGps
      ? await alertsAPI.updateStatus({ deviceId, eventId, status: 'read' })
      : isAnnouncement
        ? await announcementsAPI.markRead(announcementId)
        : await panelNotificationsAPI.markRead(eventKey);
    if (isGps) {
      setCachedFeedRead('gpsResult', (item) => String(item.device_id) === String(deviceId) && String(item.id) === String(eventId), { unreadDelta: 1 });
    } else if (isAnnouncement) {
      setCachedFeedRead('announcementResult', (item) => String(item.announcement_id) === String(announcementId), { unreadDelta: 1 });
    } else {
      setCachedFeedRead('businessResult', (item) => String(item.id) === String(eventKey), { unreadDelta: 1 });
    }
    invalidatePendingNotificationRequests();
    return result;
  },
  updateGpsStatus: async ({ deviceId, eventId, status }) => {
    const result = await alertsAPI.updateStatus({ deviceId, eventId, status });
    updateCachedNotificationFeed('gpsResult', (item) => (
      String(item.device_id) === String(deviceId) && String(item.id) === String(eventId)
        ? {
          ...item,
          status,
          ...(status === 'resolved' ? { is_resolved: true } : { is_read: true }),
        }
        : item
    ), { unreadDelta: status === 'unread' ? 0 : 1 });
    invalidatePendingNotificationRequests();
    return result;
  },
  markAllRead: async () => {
    const results = await Promise.allSettled([
      panelNotificationsAPI.markAllRead(),
      alertsAPI.markAllRead(),
      announcementsAPI.markAllRead(),
    ]);
    if (results[0].status === 'fulfilled') {
      setCachedFeedRead('businessResult', () => true, { resetUnreadCounts: true });
    }
    if (results[1].status === 'fulfilled') {
      setCachedFeedRead('gpsResult', () => true, { resetUnreadCounts: true });
    }
    if (results[2].status === 'fulfilled') {
      setCachedFeedRead('announcementResult', () => true, { resetUnreadCounts: true });
    }
    invalidatePendingNotificationRequests();
    return results;
  },
};

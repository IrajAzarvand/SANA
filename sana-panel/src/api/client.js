import axios from 'axios';

// API URL is configured per environment.
// Development defaults to the local backend; production defaults to same-origin.
const API_BASE_URL =
  import.meta.env.VITE_API_URL ||
  (import.meta.env.DEV ? 'http://192.168.1.132:8000/api' : '/api');

const AUTH_KEYS = ['sana_access_token', 'sana_refresh_token', 'sana_user'];

const apiClient = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
  timeout: 15000,
});

// نشست موقت در sessionStorage و نشست ماندگار در localStorage نگهداری می‌شود.
export function getAuthStorage() {
  if (
    sessionStorage.getItem('sana_access_token') ||
    sessionStorage.getItem('sana_refresh_token')
  ) {
    return sessionStorage;
  }
  return localStorage;
}

export function getAuthToken() {
  return getAuthStorage().getItem('sana_access_token');
}

export function setAuthItem(key, value) {
  getAuthStorage().setItem(key, value);
}

export function clearAuthData() {
  for (const storage of [localStorage, sessionStorage]) {
    AUTH_KEYS.forEach((key) => storage.removeItem(key));
  }
}

export function saveAuthSession(data, remember) {
  clearAuthData();
  const storage = remember ? localStorage : sessionStorage;
  storage.setItem('sana_access_token', data.access);
  storage.setItem('sana_refresh_token', data.refresh);
  storage.setItem('sana_user', JSON.stringify(data.user));
}

// درخواست‌های هم‌زمان فقط یک بار توکن را تمدید می‌کنند.
let refreshInFlight = null;

async function rotateRefreshToken(expectedRefreshToken) {
  const storage = getAuthStorage();
  const refreshToken = storage.getItem('sana_refresh_token');
  if (!refreshToken) {
    throw new Error('No refresh token');
  }

  // Another browser tab may have rotated the shared token while this tab
  // waited for the cross-tab lock. Reuse its new access token instead.
  if (refreshToken !== expectedRefreshToken) {
    const currentAccess = storage.getItem('sana_access_token');
    if (currentAccess) return currentAccess;
  }

  let response;
  try {
    response = await axios.post(
      `${API_BASE_URL}/auth/refresh/`,
      { refresh: refreshToken },
      { timeout: 15000 },
    );
  } catch (error) {
    // Another tab may have completed the same refresh rotation first.
    // Its server-side rotation can succeed before its HTTP response reaches
    // the browser, so this tab's replay receives 401 while the winning tab is
    // still waiting to persist the replacement token pair. Do not log out
    // during that in-flight window. The refresh request timeout is 15 seconds;
    // wait up to the same bound for the winning tab to publish its new pair.
    if (error.response?.status === 401) {
      const deadline = Date.now() + 15000;
      while (Date.now() < deadline) {
        await new Promise((resolve) => window.setTimeout(resolve, 100));
        const latestStorage = getAuthStorage();
        const latestRefresh = latestStorage.getItem('sana_refresh_token');
        const latestAccess = latestStorage.getItem('sana_access_token');
        if (latestRefresh && latestRefresh !== refreshToken && latestAccess) {
          return latestAccess;
        }
      }
    }
    throw error;
  }
  const access = response.data?.access;
  if (!access) {
    throw new Error('Refresh response did not contain an access token');
  }

  storage.setItem('sana_access_token', access);
  if (response.data?.refresh) {
    storage.setItem('sana_refresh_token', response.data.refresh);
  }
  return access;
}

export function refreshAccessToken() {
  if (!refreshInFlight) {
    refreshInFlight = (async () => {
      const initialRefreshToken = getAuthStorage().getItem('sana_refresh_token');
      if (!initialRefreshToken) {
        throw new Error('No refresh token');
      }

      const rotate = () => rotateRefreshToken(initialRefreshToken);
      // localStorage is shared by tabs when "remember me" is enabled. The
      // Web Locks API ensures only one tab rotates that shared refresh token.
      if (typeof navigator !== 'undefined' && navigator.locks?.request) {
        return navigator.locks.request('sana-auth-refresh', rotate);
      }
      return rotate();
    })().finally(() => {
      refreshInFlight = null;
    });
  }

  return refreshInFlight;
}

export function clearAuthSession() {
  clearAuthData();
  window.location.href = '/login';
}

// Interceptor برای افزودن توکن به همه درخواست‌ها
apiClient.interceptors.request.use(
  (config) => {
    const token = getAuthToken();
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => Promise.reject(error)
);

// Interceptor برای مدیریت خطای 401 (توکن منقضی)
apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config;

    if (
      error.response?.status !== 401 ||
      !originalRequest ||
      originalRequest._retry ||
      originalRequest.url?.includes('/auth/login/') ||
      originalRequest.url?.includes('/auth/refresh/')
    ) {
      return Promise.reject(error);
    }

    originalRequest._retry = true;
    try {
      const access = await refreshAccessToken();
      originalRequest.headers = originalRequest.headers || {};
      originalRequest.headers.Authorization = `Bearer ${access}`;
      return apiClient(originalRequest);
    } catch (refreshError) {
      // فقط رد شدن قطعی Refresh Token به معنی پایان نشست است؛
      // خطای شبکه نباید کاربر را به‌اشتباه از پنل خارج کند.
      if ([400, 401, 403].includes(refreshError.response?.status) || refreshError.message === 'No refresh token') {
        clearAuthSession();
      }
      return Promise.reject(refreshError);
    }
  }
);

export default apiClient;

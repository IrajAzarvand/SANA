import { useState, useEffect, useCallback, useRef } from 'react';
import { createRequestSequence } from '../utils/requestSequence.js';

/**
 * هوک سفارشی برای فراخوانی API
 *
 * @param {Function} apiFunction - تابع API که باید فراخوانی شود
 * @param {Array} deps - وابستگی‌ها (مثل useEffect)
 * @param {Object} options - تنظیمات اضافی
 * @returns {Object} { data, loading, error, refreshError, refetch }
 */
export function useApi(apiFunction, deps = [], options = {}) {
  const { immediate = true, initialData = null, keepDataOnRefetch = false } = options;

  const [data, setData] = useState(initialData);
  const [loading, setLoading] = useState(immediate);
  const [error, setError] = useState(null);
  const [refreshError, setRefreshError] = useState(null);
  const isMountedRef = useRef(true);
  const hasLoadedRef = useRef(false);
  const requestSequenceRef = useRef(null);
  if (!requestSequenceRef.current) requestSequenceRef.current = createRequestSequence();

  const fetchData = useCallback(async () => {
    const requestId = requestSequenceRef.current.next();
    const isCurrentRequest = () => (
      isMountedRef.current && requestSequenceRef.current.isCurrent(requestId)
    );

    if (!keepDataOnRefetch || !hasLoadedRef.current) {
      setLoading(true);
    }
    setError(null);
    setRefreshError(null);

    try {
      const result = await apiFunction();
      if (isCurrentRequest()) {
        setData(result);
        hasLoadedRef.current = true;
      }
      return result;
    } catch (requestError) {
      if (isCurrentRequest()) {
        if (keepDataOnRefetch && hasLoadedRef.current) {
          setRefreshError(requestError);
        } else {
          setError(requestError);
        }
      }
      throw requestError;
    } finally {
      if (isCurrentRequest()) {
        setLoading(false);
      }
    }
  }, [apiFunction, keepDataOnRefetch]);

  useEffect(() => {
    isMountedRef.current = true;
    if (immediate) {
      // Defer the request to avoid synchronous state updates inside the effect body.
      Promise.resolve().then(() => fetchData()).catch(() => {});
    }
    return () => {
      isMountedRef.current = false;
      // Invalidate any request still pending when dependencies change or the hook unmounts.
      requestSequenceRef.current.invalidate();
    };
  }, deps); // eslint-disable-line react-hooks/exhaustive-deps

  return { data, loading, error, refreshError, refetch: fetchData };
}

import { AlertCircle, RefreshCw } from 'lucide-react';
import Button from './Button';
import { getApiErrorMessage } from '../utils/apiErrorMessage.js';

export default function ErrorState({ error, onRetry, compact = false }) {
  const message = getApiErrorMessage(error);
  const handleRetry = async () => {
    try {
      await onRetry?.();
    } catch {
      // The owning request hook updates the visible error state.
    }
  };

  if (compact) {
    return (
      <div
        role="alert"
        className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-field border border-warning/30 bg-warning/10 px-3 py-2"
      >
        <div className="flex items-start gap-2 min-w-0">
          <AlertCircle size={16} className="text-warning shrink-0 mt-0.5" aria-hidden="true" />
          <p className="text-xs text-text-secondary">{message}</p>
        </div>
        {onRetry && (
          <Button size="sm" variant="secondary" icon={RefreshCw} onClick={handleRetry}>
            تلاش دوباره
          </Button>
        )}
      </div>
    );
  }

  return (
    <div role="alert" className="flex flex-col items-center justify-center py-16 px-4 text-center gap-4">
      <div className="w-16 h-16 rounded-card bg-danger/10 flex items-center justify-center">
        <AlertCircle size={28} className="text-danger" aria-hidden="true" />
      </div>
      <div>
        <h3 className="text-base font-semibold text-text-primary mb-1">
          خطا در دریافت اطلاعات
        </h3>
        <p className="text-sm text-text-muted max-w-md">
          {message}
        </p>
      </div>
      {onRetry && (
        <Button variant="secondary" icon={RefreshCw} onClick={handleRetry}>
          تلاش دوباره
        </Button>
      )}
    </div>
  );
}

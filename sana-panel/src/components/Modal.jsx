import { X } from 'lucide-react';
import { useEffect, useId, useRef } from 'react';
import {
  acquireBodyScrollLock,
  getFocusableElements,
  handleModalKeyDown,
  isTopmostModal,
} from '../utils/modalAccessibility.js';

export default function Modal({ open, onClose, title, children, footer, size = 'md' }) {
  const dialogRef = useRef(null);
  const previousFocusRef = useRef(null);
  const onCloseRef = useRef(onClose);
  const titleId = useId();

  // Keep the latest callback without restarting the modal lifecycle effect
  // whenever a parent renders a new inline onClose function.
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open) return undefined;

    const dialog = dialogRef.current;
    previousFocusRef.current = document.activeElement;
    const releaseBodyScrollLock = acquireBodyScrollLock(document.body);

    const focusables = dialog ? getFocusableElements(dialog) : [];
    (focusables[0] || dialog)?.focus();

    const handleKeyDown = (event) => {
      if (!dialog || !isTopmostModal(dialog)) return;
      handleModalKeyDown(event, dialog, () => onCloseRef.current?.());
    };

    document.addEventListener('keydown', handleKeyDown);

    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      releaseBodyScrollLock();

      const previousFocus = previousFocusRef.current;
      if (previousFocus?.isConnected && typeof previousFocus.focus === 'function') {
        previousFocus.focus();
      }
      previousFocusRef.current = null;
    };
  }, [open]);

  if (!open) return null;

  const sizes = {
    sm: 'max-w-md',
    md: 'max-w-lg',
    lg: 'max-w-2xl',
    xl: 'max-w-4xl',
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto p-2 sm:p-4">
      <div
        className="absolute inset-0 bg-black/60 backdrop-blur-sm"
        onClick={onClose}
        aria-hidden="true"
      />

      <div
        ref={dialogRef}
        data-sana-modal="true"
        role="dialog"
        aria-modal="true"
        aria-labelledby={title ? titleId : undefined}
        aria-label={title ? undefined : 'پنجره محاوره‌ای'}
        tabIndex={-1}
        className={`relative w-full ${sizes[size] || sizes.md} bg-bg-elevated border border-border-base rounded-card shadow-2xl max-h-[calc(100dvh-1rem)] sm:max-h-[90vh] flex min-h-0 flex-col outline-none`}
      >
        <div className="flex items-center justify-between px-3 sm:px-5 py-3 sm:py-4 border-b border-border-base">
          <h2 id={titleId} className="text-base font-semibold text-text-primary">
            {title}
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="بستن پنجره"
            className="p-1.5 rounded-field text-text-muted hover:bg-bg-hover hover:text-text-primary transition-colors"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto p-3 sm:p-5">
          {children}
        </div>

        {footer && (
          <div className="flex items-center justify-end gap-2 px-3 sm:px-5 py-3 sm:py-4 border-t border-border-base">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}

import { useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { LoaderCircle } from 'lucide-react';
import { createSubmissionGuard } from '../utils/submissionGuard.js';

export default function Button({ children, pendingText, pending: externallyPending = false, variant = 'primary', size = 'md', icon: Icon, onClick, disabled = false, ...props }) {
  const [pending, setPending] = useState(false);
  const [formPending, setFormPending] = useState(false);
  const buttonRef = useRef(null);
  const isPending = pending || formPending || externallyPending;
  const guardRef = useRef(null);
  if (guardRef.current == null) guardRef.current = createSubmissionGuard();
  const variants = { primary: 'bg-brand-500 hover:bg-brand-400 active:bg-brand-600 text-bg-base font-medium', secondary: 'bg-bg-hover hover:bg-bg-overlay text-text-primary border border-border-base', ghost: 'text-text-secondary hover:bg-bg-hover hover:text-text-primary', danger: 'bg-danger/10 hover:bg-danger/20 text-danger border border-danger/30' };
  const sizes = { sm: 'px-3 py-1.5 text-xs', md: 'px-4 py-2 text-sm', lg: 'px-5 py-2.5 text-base' };
  const iconSize = size === 'sm' ? 14 : 16;

  useEffect(() => {
    const button = buttonRef.current;
    const form = button?.form;
    if (!form || button.type !== 'submit') return undefined;

    const handleSubmissionState = (event) => {
      setFormPending(Boolean(event.detail?.pending));
    };
    form.addEventListener('sana:submission-state', handleSubmissionState);
    return () => form.removeEventListener('sana:submission-state', handleSubmissionState);
  }, [props.form, props.type]);

  const handleClick = (event) => {
    if (!onClick) return;
    const outcome = guardRef.current.run(() => onClick(event));
    if (!outcome.accepted) {
      event.preventDefault();
      return;
    }
    if (outcome.value && typeof outcome.value.then === 'function') {
      flushSync(() => setPending(true));
      Promise.resolve(outcome.value).then(
        () => setPending(false),
        () => setPending(false),
      );
    }
  };

  return (
    <button
      ref={buttonRef}
      {...props}
      onClick={handleClick}
      disabled={disabled || isPending}
      aria-busy={isPending || props['aria-busy'] || undefined}
      className={`inline-flex items-center gap-2 rounded-field transition-colors disabled:opacity-50 disabled:cursor-not-allowed ${variants[variant]} ${sizes[size]}`}
    >
      <span className={`relative inline-flex h-4 shrink-0 items-center justify-center overflow-hidden transition-[width] ${isPending || Icon ? 'w-4' : 'w-0'}`} aria-hidden="true">
        <LoaderCircle
          size={iconSize}
          className={`absolute inset-0 transition-opacity ${isPending ? 'animate-spin opacity-100' : 'opacity-0'}`}
        />
        {Icon && (
          <Icon
            size={iconSize}
            className={`absolute inset-0 transition-opacity ${isPending ? 'opacity-0' : 'opacity-100'}`}
          />
        )}
      </span>
      <span>{isPending ? (pendingText || 'در حال انجام…') : children}</span>
    </button>
  );
}

import { useRef, useState } from 'react';
import { createSubmissionGuard } from '../utils/submissionGuard.js';

/** Prevents duplicate submissions and lets React manage the pending UI state. */
export default function Form({ onSubmit, children, className = '', ...props }) {
  const [submitting, setSubmitting] = useState(false);
  const guardRef = useRef(null);
  if (guardRef.current == null) guardRef.current = createSubmissionGuard();

  const handleSubmit = (event) => {
    event.preventDefault();
    const outcome = guardRef.current.run(() => onSubmit?.(event));
    if (!outcome.accepted) return;

    if (outcome.value && typeof outcome.value.then === 'function') {
      setSubmitting(true);
      Promise.resolve(outcome.value).then(
        () => setSubmitting(false),
        () => setSubmitting(false),
      );
    }
  };

  return (
    <form {...props} onSubmit={handleSubmit} aria-busy={submitting || undefined}>
      <fieldset disabled={submitting} className={`m-0 min-w-0 border-0 p-0 ${className}`}>
        {children}
      </fieldset>
    </form>
  );
}

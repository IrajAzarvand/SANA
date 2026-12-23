import { useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { createSubmissionGuard } from '../utils/submissionGuard.js';

const publishSubmissionState = (form, pending) => {
  form.dispatchEvent(new CustomEvent('sana:submission-state', {
    detail: { pending },
  }));
};

/** Prevents duplicate submissions and synchronously reflects pending state in the UI. */
export default function Form({ onSubmit, children, className = '', ...props }) {
  const [submitting, setSubmitting] = useState(false);
  const guardRef = useRef(null);
  if (guardRef.current == null) guardRef.current = createSubmissionGuard();

  const handleSubmit = (event) => {
    event.preventDefault();
    const formElement = event.currentTarget;
    const finishSubmission = () => {
      flushSync(() => {
        setSubmitting(false);
        publishSubmissionState(formElement, false);
      });
    };

    let outcome;
    try {
      outcome = guardRef.current.run(() => {
        flushSync(() => {
          setSubmitting(true);
          publishSubmissionState(formElement, true);
        });
        return onSubmit?.(event);
      });
    } catch (error) {
      finishSubmission();
      throw error;
    }
    if (!outcome.accepted) return;

    if (outcome.value && typeof outcome.value.then === 'function') {
      Promise.resolve(outcome.value).then(
        finishSubmission,
        finishSubmission,
      );
    } else {
      finishSubmission();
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

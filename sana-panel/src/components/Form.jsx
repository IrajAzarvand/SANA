import { useRef } from 'react';
import { createSubmissionGuard } from '../utils/submissionGuard.js';
/** Locks every submit control associated with a form before its async handler runs. */
export default function Form({ onSubmit, children, ...props }) {
  const guardRef = useRef(null);
  if (guardRef.current == null) guardRef.current = createSubmissionGuard();
  const handleSubmit = (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const outcome = guardRef.current.run(() => onSubmit?.(event));
    if (!outcome.accepted) return;
    const controls = Array.from(document.querySelectorAll('button, input[type="submit"], input[type="image"]')).filter((control) => control.form === form && (control.tagName !== 'BUTTON' || control.type === 'submit'));
    const previousDisabled = controls.map((control) => [control, control.disabled]);
    controls.forEach((control) => { control.disabled = true; control.setAttribute('aria-busy', 'true'); });
    form.setAttribute('aria-busy', 'true');
    const release = () => {
      previousDisabled.forEach(([control, wasDisabled]) => { if (!control.isConnected) return; control.disabled = wasDisabled; control.removeAttribute('aria-busy'); });
      if (form.isConnected) form.removeAttribute('aria-busy');
    };
    if (outcome.value && typeof outcome.value.then === 'function') Promise.resolve(outcome.value).then(release, release);
    else release();
  };
  return <form {...props} onSubmit={handleSubmit}>{children}</form>;
}
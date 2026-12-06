const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[contenteditable="true"]',
  '[tabindex]:not([tabindex="-1"])',
].join(',');

const bodyLockStates = new WeakMap();

export function acquireBodyScrollLock(body) {
  if (!body) return () => {};

  let state = bodyLockStates.get(body);
  if (!state) {
    state = { count: 0, previousOverflow: body.style.overflow };
    bodyLockStates.set(body, state);
  }

  state.count += 1;
  body.style.overflow = 'hidden';

  let released = false;
  return () => {
    if (released) return;
    released = true;

    state.count = Math.max(0, state.count - 1);
    if (state.count === 0) {
      body.style.overflow = state.previousOverflow;
      bodyLockStates.delete(body);
    }
  };
}

function isFocusableVisible(element) {
  if (
    element.disabled
    || element.matches?.(':disabled')
    || element.hidden
    || element.getAttribute('aria-hidden') === 'true'
    || element.getAttribute('tabindex') === '-1'
    || element.type === 'hidden'
    || element.closest?.('[hidden], [inert], [aria-hidden="true"]')
  ) {
    return false;
  }

  const view = element.ownerDocument?.defaultView;
  const style = view?.getComputedStyle?.(element);
  if (style && (
    style.display === 'none'
    || style.visibility === 'hidden'
    || style.visibility === 'collapse'
  )) {
    return false;
  }

  // In a browser, elements without layout boxes cannot receive keyboard focus.
  if (typeof element.getClientRects === 'function' && element.getClientRects().length === 0) {
    return false;
  }

  return true;
}

export function getFocusableElements(dialog) {
  if (!dialog?.querySelectorAll) return [];

  return Array.from(dialog.querySelectorAll(FOCUSABLE_SELECTOR)).filter(isFocusableVisible);
}

export function isTopmostModal(dialog, documentRef = document) {
  if (!dialog || !documentRef?.querySelectorAll) return false;

  const dialogs = documentRef.querySelectorAll('[data-sana-modal="true"]');
  return dialogs.length > 0 && dialogs[dialogs.length - 1] === dialog;
}

export function handleModalKeyDown(event, dialog, onClose) {
  if (!event || !dialog || event.defaultPrevented) return false;

  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation?.();
    onClose?.();
    return true;
  }

  if (event.key !== 'Tab') return false;

  const focusables = getFocusableElements(dialog);
  if (focusables.length === 0) {
    event.preventDefault();
    dialog.focus?.();
    return true;
  }

  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const activeElement = dialog.ownerDocument?.activeElement;

  if (activeElement === dialog) {
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
    return true;
  }

  if (event.shiftKey && (activeElement === first || !dialog.contains(activeElement))) {
    event.preventDefault();
    last.focus();
    return true;
  }

  if (!event.shiftKey && (activeElement === last || !dialog.contains(activeElement))) {
    event.preventDefault();
    first.focus();
    return true;
  }

  return false;
}

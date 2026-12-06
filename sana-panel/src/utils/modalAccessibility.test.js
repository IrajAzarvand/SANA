import test from 'node:test';
import assert from 'node:assert/strict';
import {
  acquireBodyScrollLock,
  getFocusableElements,
  handleModalKeyDown,
  isTopmostModal,
} from './modalAccessibility.js';

function keyboardEvent(key, options = {}) {
  return {
    key,
    shiftKey: Boolean(options.shiftKey),
    defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; },
    stopPropagation() { this.propagationStopped = true; },
  };
}

function focusable(name, attributes = {}) {
  return {
    name,
    disabled: Boolean(attributes.disabled),
    hidden: Boolean(attributes.hidden),
    type: attributes.type || 'button',
    getAttribute(key) {
      return attributes[key] ?? null;
    },
    matches(selector) {
      return selector === ':disabled' && Boolean(attributes.disabled);
    },
    closest(selector) {
      return selector.includes('[hidden]') && attributes.hiddenAncestor ? {} : null;
    },
    focus() {
      this.ownerDocument.activeElement = this;
    },
  };
}

function dialogWith(elements = []) {
  const dialog = {
    ownerDocument: { activeElement: null },
    querySelectorAll: () => elements,
    contains(element) {
      return elements.includes(element) || element === this;
    },
    focus() {
      this.ownerDocument.activeElement = this;
    },
  };
  elements.forEach((element) => { element.ownerDocument = dialog.ownerDocument; });
  return dialog;
}

test('body scroll lock preserves the original overflow until the last modal closes', () => {
  const body = { style: { overflow: 'auto' } };
  const releaseFirst = acquireBodyScrollLock(body);
  const releaseSecond = acquireBodyScrollLock(body);

  assert.equal(body.style.overflow, 'hidden');
  releaseFirst();
  assert.equal(body.style.overflow, 'hidden');
  releaseSecond();
  assert.equal(body.style.overflow, 'auto');
});

test('body scroll lock release is safe to call more than once', () => {
  const body = { style: { overflow: 'scroll' } };
  const release = acquireBodyScrollLock(body);

  release();
  release();

  assert.equal(body.style.overflow, 'scroll');
});

test('focusable element lookup excludes disabled, hidden and non-tabbable controls', () => {
  const visible = focusable('visible');
  const disabled = focusable('disabled', { disabled: true });
  const hidden = focusable('hidden', { hidden: true });
  const ariaHidden = focusable('aria-hidden', { 'aria-hidden': 'true' });
  const negativeTabIndex = focusable('negative-tabindex', { tabindex: '-1' });
  const hiddenInput = focusable('hidden-input', { type: 'hidden' });
  const hiddenParentChild = focusable('hidden-parent-child', { hiddenAncestor: true });
  const editable = focusable('editable', { contenteditable: 'true' });
  const dialog = dialogWith([
    visible, disabled, hidden, ariaHidden, negativeTabIndex, hiddenInput, hiddenParentChild, editable,
  ]);

  assert.deepEqual(getFocusableElements(dialog), [visible, editable]);
});

test('Escape closes the modal and prevents the key from propagating', () => {
  const dialog = dialogWith([]);
  const event = keyboardEvent('Escape');
  let closeCount = 0;

  assert.equal(handleModalKeyDown(event, dialog, () => { closeCount += 1; }), true);
  assert.equal(closeCount, 1);
  assert.equal(event.defaultPrevented, true);
  assert.equal(event.propagationStopped, true);
});

test('Tab wraps focus from the last element to the first', () => {
  const first = focusable('first');
  const last = focusable('last');
  const dialog = dialogWith([first, last]);
  dialog.ownerDocument.activeElement = last;
  const event = keyboardEvent('Tab');

  assert.equal(handleModalKeyDown(event, dialog, () => {}), true);
  assert.equal(dialog.ownerDocument.activeElement, first);
  assert.equal(event.defaultPrevented, true);
});

test('Shift+Tab wraps focus from the first element to the last', () => {
  const first = focusable('first');
  const last = focusable('last');
  const dialog = dialogWith([first, last]);
  dialog.ownerDocument.activeElement = first;
  const event = keyboardEvent('Tab', { shiftKey: true });

  assert.equal(handleModalKeyDown(event, dialog, () => {}), true);
  assert.equal(dialog.ownerDocument.activeElement, last);
  assert.equal(event.defaultPrevented, true);
});

test('Tab from the dialog itself moves focus to the first control', () => {
  const first = focusable('first');
  const last = focusable('last');
  const dialog = dialogWith([first, last]);
  dialog.ownerDocument.activeElement = dialog;
  const event = keyboardEvent('Tab');

  assert.equal(handleModalKeyDown(event, dialog, () => {}), true);
  assert.equal(dialog.ownerDocument.activeElement, first);
});

test('Shift+Tab from the dialog itself moves focus to the last control', () => {
  const first = focusable('first');
  const last = focusable('last');
  const dialog = dialogWith([first, last]);
  dialog.ownerDocument.activeElement = dialog;
  const event = keyboardEvent('Tab', { shiftKey: true });

  assert.equal(handleModalKeyDown(event, dialog, () => {}), true);
  assert.equal(dialog.ownerDocument.activeElement, last);
});

test('a modal without focusable controls keeps focus on the dialog', () => {
  const dialog = dialogWith([]);
  const event = keyboardEvent('Tab');

  assert.equal(handleModalKeyDown(event, dialog, () => {}), true);
  assert.equal(dialog.ownerDocument.activeElement, dialog);
  assert.equal(event.defaultPrevented, true);
});

test('only the last modal in the document order is considered topmost', () => {
  const parent = {};
  const child = {};
  const documentRef = {
    querySelectorAll: () => [parent, child],
  };

  assert.equal(isTopmostModal(parent, documentRef), false);
  assert.equal(isTopmostModal(child, documentRef), true);
});

import test from 'node:test';
import assert from 'node:assert/strict';
import {
  canSubmitBranchForm,
  getUserComboBoxEmptyMessage,
} from './apiLookupUiState.js';

test('does not describe a failed username availability lookup as a new user', () => {
  const message = getUserComboBoxEmptyMessage({
    availability: 'error',
    search: 'new-user',
  });
  assert.match(message, /بررسی نام کاربری انجام نشد/);
  assert.doesNotMatch(message, /به عنوان کاربر جدید ثبت می‌شود/);
});

test('only describes a username as new after the availability check succeeds', () => {
  assert.match(
    getUserComboBoxEmptyMessage({ availability: 'available', search: 'new-user' }),
    /به عنوان کاربر جدید ثبت می‌شود/,
  );
  assert.match(
    getUserComboBoxEmptyMessage({ availability: 'checking', search: 'new-user' }),
    /در حال بررسی/,
  );
  assert.match(
    getUserComboBoxEmptyMessage({ availability: 'taken', search: 'new-user' }),
    /قبلاً/,
  );
});

test('blocks site-admin branch creation when organization lookup failed or is incomplete', () => {
  const base = {
    saving: false,
    isSiteAdmin: true,
    isMainUser: false,
    organizationsLoading: false,
    organizationsError: null,
    selectedOrganization: 12,
  };
  assert.equal(canSubmitBranchForm({ ...base, organizationsError: new Error('offline') }), false);
  assert.equal(canSubmitBranchForm({ ...base, organizationsLoading: true }), false);
  assert.equal(canSubmitBranchForm({ ...base, selectedOrganization: '' }), false);
  assert.equal(canSubmitBranchForm(base), true);
});

test('does not require the organization list for a main user with an assigned organization', () => {
  assert.equal(canSubmitBranchForm({
    saving: false,
    isSiteAdmin: false,
    isMainUser: true,
    organizationsLoading: false,
    organizationsError: new Error('offline'),
    selectedOrganization: '',
    mainUserOrganization: 27,
  }), true);
});

test('blocks main-user branch creation when the authenticated organization is unknown', () => {
  assert.equal(canSubmitBranchForm({
    saving: false,
    isSiteAdmin: false,
    isMainUser: true,
    organizationsLoading: false,
    organizationsError: null,
    selectedOrganization: '',
    mainUserOrganization: '',
  }), false);
});

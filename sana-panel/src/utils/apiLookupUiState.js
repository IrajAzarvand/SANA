export function getUserComboBoxEmptyMessage({ availability, search }) {
  if (availability === 'error') {
    return 'بررسی نام کاربری انجام نشد؛ برای جلوگیری از ثبت اشتباه، نتیجه‌ای درباره کاربر جدید نمایش داده نمی‌شود.';
  }
  if (availability === 'taken') {
    return 'این نام کاربری قبلاً در سامانه استفاده شده است';
  }
  if (availability === 'checking') {
    return 'در حال بررسی نام کاربری...';
  }
  if (availability === 'available' && search?.trim()) {
    return `کاربری از این نوع یافت نشد — «${search}» به عنوان کاربر جدید ثبت می‌شود`;
  }
  return 'کاربری از این نوع یافت نشد';
}

export function canSubmitBranchForm({
  saving,
  isSiteAdmin,
  isMainUser,
  organizationsLoading,
  organizationsError,
  selectedOrganization,
  mainUserOrganization,
}) {
  if (saving) return false;
  if (isSiteAdmin) {
    return !organizationsLoading && !organizationsError && Boolean(selectedOrganization);
  }
  if (isMainUser) return Boolean(mainUserOrganization || selectedOrganization);
  return true;
}

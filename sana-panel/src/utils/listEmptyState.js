export function getListEmptyState({ entity, hasRecords, hasFilters, archived = false }) {
  if (hasFilters) {
    return {
      title: `${entity} مطابق جستجو یا فیلترها یافت نشد`,
      description: 'عبارت جستجو یا فیلترها را تغییر دهید یا پاک کنید.',
    };
  }

  if (archived) {
    return {
      title: `مورد بایگانی‌شده‌ای یافت نشد`,
      description: `در حال حاضر ${entity} بایگانی‌شده‌ای برای نمایش وجود ندارد.`,
    };
  }

  if (!hasRecords) {
    return {
      title: `هنوز ${entity} ثبت نشده است`,
      description: `پس از ثبت ${entity}، اطلاعات آن در این بخش نمایش داده می‌شود.`,
    };
  }

  return {
    title: `${entity} یافت نشد`,
    description: 'اطلاعاتی برای نمایش با شرایط فعلی وجود ندارد.',
  };
}

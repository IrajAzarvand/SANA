import Form from '../components/Form.jsx';
import { useCallback, useMemo, useState } from 'react';
import { BellRing, Megaphone, RefreshCw, Send, History, FileCheck2 } from 'lucide-react';
import PageHeader from '../components/PageHeader';
import LoadingSpinner from '../components/LoadingSpinner';
import { announcementsAPI, usersAPI } from '../api/services/fleet';
import { organizationsAPI, branchesAPI } from '../api/services/organizations';
import { fetchAllPages } from '../utils/fetchAllPages';
import { formatJalaliDateTime } from '../utils/dateUtils';
import { useApi } from '../hooks/useApi';

const audienceLabels = {
  all: 'همه کاربران',
  site_admin: 'مدیران کل سایت',
  personal: 'کاربران شخصی',
  organization: 'کاربران یک سازمان',
  branch: 'کاربران یک شعبه',
  users: 'کاربران انتخابی',
};

export default function Announcements() {
  const [form, setForm] = useState({
    title: '',
    body: '',
    audience: 'all',
    organizationId: '',
    branchId: '',
    revisionOf: '',
    revisionNote: '',
  });
  const [selectedUserIds, setSelectedUserIds] = useState([]);
  const [userSearch, setUserSearch] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  const fetchPageData = useCallback(async () => {
    const [orgRows, branchRows, userRows, announcementRows] = await Promise.all([
      fetchAllPages(organizationsAPI.list),
      fetchAllPages(branchesAPI.list),
      fetchAllPages(usersAPI.list),
      fetchAllPages(announcementsAPI.list, { published: '1' }),
    ]);
    return {
      organizations: orgRows.filter((item) => item.status === 'active'),
      branches: branchRows.filter((item) => item.status === 'active'),
      users: userRows.filter((item) => item.is_active && !item.archived_at),
      history: announcementRows,
    };
  }, []);
  const {
    data: pageData,
    loading,
    error: lookupError,
    refetch: loadPageData,
  } = useApi(fetchPageData, []);

  const organizations = pageData?.organizations || [];
  const history = pageData?.history || [];

  const branchOptions = useMemo(
    () => (pageData?.branches || []).filter((item) => String(item.organization) === String(form.organizationId)),
    [pageData?.branches, form.organizationId],
  );
  const filteredUsers = useMemo(() => {
    const users = pageData?.users || [];
    const query = userSearch.trim().toLocaleLowerCase('fa');
    if (!query) return users;
    return users.filter((item) => {
      const label = [item.full_name, item.username, item.mobile].filter(Boolean).join(' ').toLocaleLowerCase('fa');
      return label.includes(query);
    });
  }, [pageData?.users, userSearch]);

  const updateForm = (key, value) => {
    setForm((current) => ({ ...current, [key]: value }));
    setError('');
    setSuccess('');
  };

  const toggleUser = (id) => {
    setSelectedUserIds((current) => current.includes(id)
      ? current.filter((value) => value !== id)
      : [...current, id]);
  };

  const resetForm = () => {
    setForm({
      title: '',
      body: '',
      audience: 'all',
      organizationId: '',
      branchId: '',
      revisionOf: '',
      revisionNote: '',
    });
    setSelectedUserIds([]);
    setUserSearch('');
    setError('');
    setSuccess('');
  };

  const startRevision = (item) => {
    setForm({
      title: `اصلاحیه: ${item.title || 'اطلاعیه'}`,
      body: '',
      audience: item.audience || 'all',
      organizationId: item.audience_organization_id ? String(item.audience_organization_id) : '',
      branchId: item.audience_branch_id ? String(item.audience_branch_id) : '',
      revisionOf: item.announcement_id,
      revisionNote: '',
    });
    setSelectedUserIds(item.recipient_user_ids || []);
    setSuccess('');
    setError('');
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const submit = async (event) => {
    event.preventDefault();
    setSaving(true);
    setError('');
    setSuccess('');
    const payload = {
      title: form.title.trim(),
      body: form.body.trim(),
      audience: form.audience,
    };
    if (form.audience === 'organization') payload.organization_id = Number(form.organizationId);
    if (form.audience === 'branch') payload.branch_id = Number(form.branchId);
    if (form.audience === 'users') payload.user_ids = selectedUserIds;
    if (form.revisionOf) {
      payload.revision_of = form.revisionOf;
      payload.revision_note = form.revisionNote.trim();
    }
    try {
      const result = await announcementsAPI.publish(payload);
      resetForm();
      setSuccess(`اطلاعیه برای ${result.recipient_count} کاربر منتشر شد.`);
      window.dispatchEvent(new Event('sana:notifications-updated'));
      try {
        await loadPageData();
      } catch {
        setError('اطلاعیه منتشر شد، اما بازخوانی سوابق انجام نشد؛ صفحه را دوباره بارگذاری کنید.');
      }
    } catch (requestError) {
      const data = requestError?.response?.data;
      const message = data?.detail || Object.values(data || {}).flat().filter(Boolean).join(' ');
      setError(message || 'انتشار اطلاعیه انجام نشد. لطفاً اطلاعات را بررسی کنید.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-5 pb-8">
      <PageHeader
        title="مدیریت اطلاعیه‌های سایت"
        subtitle="انتشار پیام برای گروه‌های مخاطب و مشاهده سوابق انتشار؛ اطلاعیه‌های منتشرشده قابل ویرایش یا حذف نیستند."
      />

      <section className="rounded-2xl border border-border-base bg-bg-elevated p-4 sm:p-6">
        <div className="mb-5 flex items-center gap-3">
          <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-brand-500/10 text-brand-500 theme-icon-surface"><Megaphone size={21} /></span>
          <div>
            <h2 className="text-sm font-bold text-text-primary">{form.revisionOf ? 'انتشار اطلاعیه اصلاحی' : 'انتشار اطلاعیه جدید'}</h2>
            <p className="mt-1 text-xs text-text-muted">پس از انتشار، یک نسخه ثابت برای هر مخاطب ثبت می‌شود.</p>
          </div>
        </div>

        {(error || lookupError) && <div role="alert" className="mb-4 rounded-lg border border-danger/30 bg-danger/5 px-3 py-2 text-sm text-danger">{error || 'دریافت اطلاعات مخاطبان یا سوابق اطلاعیه‌ها ناموفق بود.'}</div>}
        {success && <div role="status" className="mb-4 rounded-lg border border-success/30 bg-success/5 px-3 py-2 text-sm text-success">{success}</div>}

        <Form onSubmit={submit} className="space-y-4">
          <div>
            <label htmlFor="announcement-title" className="mb-1.5 block text-xs font-medium text-text-secondary">عنوان اطلاعیه</label>
            <input id="announcement-title" value={form.title} onChange={(event) => updateForm('title', event.target.value)} maxLength={200} required className="w-full rounded-xl border border-border-base bg-bg-base px-3 py-3 text-sm text-text-primary outline-none focus:border-brand-500" placeholder="عنوان کوتاه و روشن" />
          </div>
          <div>
            <label htmlFor="announcement-body" className="mb-1.5 block text-xs font-medium text-text-secondary">متن اطلاعیه</label>
            <textarea id="announcement-body" value={form.body} onChange={(event) => updateForm('body', event.target.value)} maxLength={20000} rows={6} required className="w-full resize-y rounded-xl border border-border-base bg-bg-base px-3 py-3 text-sm leading-7 text-text-primary outline-none focus:border-brand-500" placeholder="متن کامل اطلاعیه را بنویسید..." />
          </div>
          <div>
            <label htmlFor="announcement-audience" className="mb-1.5 block text-xs font-medium text-text-secondary">گروه مخاطبان</label>
            <select id="announcement-audience" value={form.audience} onChange={(event) => { updateForm('audience', event.target.value); setSelectedUserIds([]); }} className="w-full rounded-xl border border-border-base bg-bg-base px-3 py-3 text-sm text-text-primary outline-none focus:border-brand-500">
              {Object.entries(audienceLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </div>

          {form.audience === 'organization' && (
            <div>
              <label htmlFor="announcement-organization" className="mb-1.5 block text-xs font-medium text-text-secondary">سازمان</label>
              <select id="announcement-organization" value={form.organizationId} onChange={(event) => updateForm('organizationId', event.target.value)} required className="w-full rounded-xl border border-border-base bg-bg-base px-3 py-3 text-sm text-text-primary">
                <option value="">انتخاب سازمان فعال</option>
                {organizations.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select>
            </div>
          )}

          {form.audience === 'branch' && (
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="announcement-branch-org" className="mb-1.5 block text-xs font-medium text-text-secondary">سازمان</label>
                <select id="announcement-branch-org" value={form.organizationId} onChange={(event) => { updateForm('organizationId', event.target.value); updateForm('branchId', ''); }} required className="w-full rounded-xl border border-border-base bg-bg-base px-3 py-3 text-sm text-text-primary">
                  <option value="">انتخاب سازمان</option>
                  {organizations.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
                </select>
              </div>
              <div>
                <label htmlFor="announcement-branch" className="mb-1.5 block text-xs font-medium text-text-secondary">شعبه</label>
                <select id="announcement-branch" value={form.branchId} onChange={(event) => updateForm('branchId', event.target.value)} required disabled={!form.organizationId} className="w-full rounded-xl border border-border-base bg-bg-base px-3 py-3 text-sm text-text-primary disabled:opacity-50">
                  <option value="">انتخاب شعبه فعال</option>
                  {branchOptions.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
                </select>
              </div>
            </div>
          )}

          {form.audience === 'users' && (
            <div className="rounded-xl border border-border-base p-3">
              <div className="mb-2 flex items-center justify-between gap-2">
                <label htmlFor="announcement-user-search" className="text-xs font-medium text-text-secondary">انتخاب کاربران</label>
                <span className="text-[11px] text-text-muted">{selectedUserIds.length} انتخاب‌شده</span>
              </div>
              <input id="announcement-user-search" value={userSearch} onChange={(event) => setUserSearch(event.target.value)} className="mb-3 w-full rounded-lg border border-border-base bg-bg-base px-3 py-2.5 text-sm text-text-primary" placeholder="جستجو بر اساس نام یا نام کاربری..." />
              <div className="max-h-56 space-y-1 overflow-y-auto">
                {filteredUsers.map((item) => {
                  const label = item.full_name || item.username;
                  return (
                    <label key={item.id} className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-2 text-sm text-text-secondary hover:bg-bg-hover">
                      <input type="checkbox" checked={selectedUserIds.includes(item.id)} onChange={() => toggleUser(item.id)} />
                      <span className="min-w-0 flex-1 truncate">{label}</span>
                      <span className="text-[10px] text-text-muted">{item.username}</span>
                    </label>
                  );
                })}
                {filteredUsers.length === 0 && <p className="py-4 text-center text-xs text-text-muted">کاربری پیدا نشد.</p>}
              </div>
            </div>
          )}

          {form.revisionOf && (
            <div className="rounded-xl border border-warning/30 bg-warning/5 p-3">
              <p className="text-xs font-semibold text-warning">این پیام به‌عنوان اصلاحیه منتشر می‌شود و نسخه قبلی تغییر نخواهد کرد.</p>
              <label htmlFor="announcement-revision-note" className="mb-1.5 mt-3 block text-xs font-medium text-text-secondary">توضیح اصلاحات</label>
              <textarea id="announcement-revision-note" value={form.revisionNote} onChange={(event) => updateForm('revisionNote', event.target.value)} rows={2} required className="w-full rounded-lg border border-border-base bg-bg-base px-3 py-2.5 text-sm text-text-primary" placeholder="چه چیزی در این نسخه اصلاح شده است؟" />
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2">
            <button type="submit" disabled={saving || !form.title.trim() || !form.body.trim() || (form.audience === 'organization' && !form.organizationId) || (form.audience === 'branch' && !form.branchId) || (form.audience === 'users' && selectedUserIds.length === 0) || (form.revisionOf && !form.revisionNote.trim())} className="inline-flex items-center gap-2 rounded-xl bg-brand-500 px-4 py-3 text-sm font-semibold text-white transition-colors hover:bg-brand-600 disabled:cursor-not-allowed disabled:opacity-50">
              {saving ? <RefreshCw size={17} className="animate-spin" /> : <Send size={17} />}
              {saving ? 'در حال انتشار...' : 'انتشار اطلاعیه'}
            </button>
            {form.revisionOf && <button type="button" onClick={resetForm} className="rounded-xl border border-border-base px-4 py-3 text-sm text-text-secondary hover:bg-bg-hover">لغو اصلاحیه</button>}
          </div>
        </Form>
      </section>

      <section className="rounded-2xl border border-border-base bg-bg-elevated p-4 sm:p-6">
        <div className="mb-4 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <History size={19} className="text-text-muted" />
            <h2 className="text-sm font-bold text-text-primary">سوابق اطلاعیه‌های منتشرشده</h2>
          </div>
          <button type="button" onClick={loadPageData} disabled={loading} className="rounded-lg p-2 text-text-muted hover:bg-bg-hover disabled:opacity-50" title="بازخوانی"><RefreshCw size={16} className={loading ? 'animate-spin' : ''} /></button>
        </div>
        {loading ? <div className="py-8"><LoadingSpinner /></div>
          : history.length === 0 ? <div className="py-8 text-center text-sm text-text-muted"><BellRing size={24} className="mx-auto mb-2 opacity-50" />هنوز اطلاعیه‌ای منتشر نشده است.</div>
            : <div className="space-y-3">
              {history.map((item) => (
                <article key={item.announcement_id} className="rounded-xl border border-border-base p-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <h3 className="text-sm font-semibold text-text-primary">{item.title}</h3>
                      <p className="mt-1 text-xs text-text-muted">{audienceLabels[item.audience] || item.audience} · {formatJalaliDateTime(item.published_at)}</p>
                      <p className="mt-2 whitespace-pre-line text-sm leading-6 text-text-secondary">{item.body}</p>
                      {item.revision_note && <p className="mt-2 text-xs text-warning">توضیح اصلاحیه: {item.revision_note}</p>}
                      <p className="mt-2 text-[10px] text-text-muted">شناسه: <span dir="ltr" className="font-mono">{item.announcement_id}</span> · مخاطبان ثبت‌شده: {item.recipient_user_ids?.length || 0}</p>
                    </div>
                    <button type="button" onClick={() => startRevision(item)} className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-border-base px-3 py-2 text-xs font-medium text-text-secondary hover:bg-bg-hover">
                      <FileCheck2 size={15} /> انتشار اصلاحیه
                    </button>
                  </div>
                </article>
              ))}
            </div>}
      </section>
    </div>
  );
}

import Form from '../components/Form.jsx';
import { useState, useMemo, useCallback, useEffect } from 'react';
import { Search, Plus, Building2, Pencil, Archive, RotateCcw, Eye, Phone, MapPin } from 'lucide-react';
import PageHeader from '../components/PageHeader';
import Card from '../components/Card';
import Badge from '../components/Badge';
import Button from '../components/Button';
import Input from '../components/Input';
import Select from '../components/Select';
import Modal from '../components/Modal';
import ActionMenu from '../components/ActionMenu';
import LoadingSpinner from '../components/LoadingSpinner';
import EmptyState from '../components/EmptyState';
import { getListEmptyState } from '../utils/listEmptyState';
import ErrorState from '../components/ErrorState';
import { useAuth } from '../context/AuthContext';
import { organizationsAPI, branchesAPI } from '../api/services/organizations';
import { useApi } from '../hooks/useApi';
import { fetchAllPages } from '../utils/fetchAllPages';
import { canSubmitBranchForm } from '../utils/apiLookupUiState.js';
import { getApiErrorMessage, getApiErrorMessages } from '../utils/apiErrorMessage.js';

export default function Branches() {
  const [search, setSearch] = useState('');
  const [filterOrg, setFilterOrg] = useState('');
  const [modalOpen, setModalOpen] = useState(false);
  const [editingBranch, setEditingBranch] = useState(null);
  const [archiveBranch, setArchiveBranch] = useState(null);
  const [archiveBranchName, setArchiveBranchName] = useState('');
  const [showArchived, setShowArchived] = useState(false);
  const [viewBranch, setViewBranch] = useState(null);
  const [viewLoading, setViewLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [form, setForm] = useState({
    organization: '', name: '', code: '', phone: '', address: '', status: 'active',
  });

  const { user: currentUser, isSiteAdmin, isMainUser } = useAuth();
  const mainUserOrganization = currentUser?.organization?.id ?? currentUser?.organization ?? '';

  // دریافت شعبه‌ها
  const fetchBranches = useCallback(async () => {
    return fetchAllPages(branchesAPI.list, showArchived ? { archived: 'true' } : {});
  }, [showArchived]);

  // دریافت سازمان‌ها (برای فیلتر و فرم)
  const fetchOrgs = useCallback(() => fetchAllPages(organizationsAPI.list), []);

  const { data: branches, loading, error, refetch } = useApi(fetchBranches, [showArchived]);
  const {
    data: organizations,
    loading: organizationsLoading,
    error: organizationsError,
    refetch: refetchOrganizations,
  } = useApi(fetchOrgs, []);

  const canSaveBranch = canSubmitBranchForm({
    saving,
    isSiteAdmin,
    isMainUser,
    organizationsLoading,
    organizationsError,
    selectedOrganization: form.organization,
    mainUserOrganization,
  });

  // اگه Main User بود، توی فرم، سازمانش رو پیش‌فرض انتخاب کن
  useEffect(() => {
    if (isMainUser && organizations?.length === 1 && !form.organization) {
      // Apply the default organization once it has loaded for the main user.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setForm((f) => ({ ...f, organization: organizations[0].id }));
    }
  }, [isMainUser, organizations]); // eslint-disable-line react-hooks/exhaustive-deps

  // فیلتر
  const filtered = useMemo(() => {
    if (!branches) return [];
    return branches.filter((b) => {
      if (search && !b.name.includes(search) && !b.code.includes(search)) return false;
      if (filterOrg && b.organization !== Number(filterOrg)) return false;
      return true;
    });
  }, [branches, search, filterOrg]);

  const orgOptions = useMemo(() => {
    return (organizations || [])
      .filter((organization) => (
        organization.status !== 'archived'
        || (editingBranch && String(organization.id) === String(editingBranch.organization))
      ))
      .map((organization) => ({ value: organization.id, label: organization.name }));
  }, [organizations, editingBranch]);

  // افزودن/ویرایش
  const handleSubmit = async (e) => {
    e.preventDefault();
    const organizationId = isMainUser
      ? (mainUserOrganization || form.organization)
      : form.organization;
    if (isMainUser && !organizationId) {
      alert('اطلاعات سازمان حساب شما در دسترس نیست؛ لطفاً دوباره وارد شوید یا با مدیر سامانه تماس بگیرید.');
      return;
    }
    if (isSiteAdmin && (organizationsLoading || organizationsError || !organizationId)) return;
    setSaving(true);
    try {
      const payload = { ...form, organization: organizationId };
      if (editingBranch) {
        await branchesAPI.update(editingBranch.id, payload);
      } else {
        await branchesAPI.create(payload);
      }
      setModalOpen(false);
      setEditingBranch(null);
      setForm({
        organization: isMainUser ? (mainUserOrganization || organizations?.[0]?.id || '') : '',
        name: '', code: '', phone: '', address: '', status: 'active',
      });
      refetch();
    } catch (err) {
      console.error('Error saving branch:', err);
      const errMsg = getApiErrorMessages(err).join('\n');
      alert('خطا در ذخیره شعبه:\n' + errMsg);
    } finally {
      setSaving(false);
    }
  };

  const handleEdit = (branch) => {
    setEditingBranch(branch);
    setForm({
      organization: branch.organization,
      name: branch.name,
      code: branch.code,
      phone: branch.phone || '',
      address: branch.address || '',
      status: branch.status,
    });
    setModalOpen(true);
  };

  const handleView = async (branch) => {
    setViewBranch(branch);
    setViewLoading(true);
    try {
      const details = await branchesAPI.get(branch.id);
      setViewBranch(details);
    } catch (err) {
      console.error('Error loading branch details:', err);
      setViewBranch(null);
      alert(getApiErrorMessage(err));
    } finally {
      setViewLoading(false);
    }
  };

  const handleArchive = (branch) => {
    setArchiveBranch(branch);
    setArchiveBranchName('');
  };

  const confirmArchiveBranch = async () => {
    if (!archiveBranch || archiveBranchName.trim() !== archiveBranch.name) return;
    try {
      await branchesAPI.archive(archiveBranch.id);
      setArchiveBranch(null);
      setArchiveBranchName('');
      refetch();
    } catch (err) {
      console.error('Error archiving branch:', err);
      alert(getApiErrorMessage(err));
    }
  };

  const handleRestore = async (branch) => {
    if (!window.confirm(`شعبه «${branch.name}» از بایگانی خارج شود؟`)) return;
    try {
      await branchesAPI.restore(branch.id);
      refetch();
    } catch (err) {
      console.error('Error restoring branch:', err);
      alert(getApiErrorMessage(err));
    }
  };

  const getMenuItems = (branch) => {
    const items = [];

    if (!showArchived && (isSiteAdmin || isMainUser)) {
      items.push({
        label: 'ویرایش',
        icon: Pencil,
        onClick: () => handleEdit(branch),
      });
    }

    if (isSiteAdmin && showArchived) {
      items.push({
        label: 'بازیابی از بایگانی',
        icon: RotateCcw,
        onClick: () => handleRestore(branch),
      });
    } else if (isSiteAdmin) {
      items.push({
        label: 'بایگانی',
        icon: Archive,
        variant: 'danger',
        onClick: () => handleArchive(branch),
      });
    }

    items.push({
      label: 'مشاهده جزئیات',
      icon: Eye,
      onClick: () => handleView(branch),
    });

    return items;
  };

  if (loading) {
    return (
      <div className="space-y-6">
        <PageHeader title="شعبه‌ها" subtitle="در حال بارگذاری..." />
        <Card><LoadingSpinner /></Card>
      </div>
    );
  }

  if (error) {
    return (
      <div className="space-y-6">
        <PageHeader title="شعبه‌ها" subtitle="خطا در دریافت اطلاعات" />
        <Card><ErrorState error={error} onRetry={refetch} /></Card>
      </div>
    );
  }

  return (
    <div className="space-y-6">

      <PageHeader
        title="شعبه‌ها"
        subtitle={`${filtered.length} شعبه ثبت شده`}
        actions={
          (isSiteAdmin || isMainUser) ? (
            <Button icon={Plus} onClick={() => {
              setEditingBranch(null);
              setForm({
                organization: isMainUser ? (mainUserOrganization || organizations?.[0]?.id || '') : '',
                name: '', code: '', phone: '', address: '', status: 'active',
              });
              setModalOpen(true);
            }}>
              افزودن شعبه
            </Button>
          ) : null
        }
      />

      {organizationsError && <ErrorState error={organizationsError} onRetry={refetchOrganizations} compact />}

      {/* فیلترها */}
      <Card>
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div className="text-sm text-text-secondary">
            {showArchived ? 'نمایش شعب بایگانی‌شده' : 'نمایش شعب فعال و غیربایگانی'}
          </div>
          {isSiteAdmin && (
            <Button variant="secondary" size="sm" onClick={() => setShowArchived((value) => !value)}>
              {showArchived ? 'بازگشت به شعب فعال' : 'مشاهده بایگانی'}
            </Button>
          )}
        </div>
        <div className={`grid grid-cols-1 gap-4 ${isSiteAdmin ? 'md:grid-cols-2' : ''}`}>
          <Input
            icon={Search}
            placeholder="جستجوی نام یا کد شعبه..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          {isSiteAdmin && (
            <Select
              placeholder="همه شرکت‌ها"
              value={filterOrg}
              onChange={(e) => setFilterOrg(e.target.value)}
              options={orgOptions}
            />
          )}
        </div>
      </Card>

      {/* جدول */}
      <Card>
        {filtered.length === 0 ? (
          <EmptyState
            icon={Building2}
            {...getListEmptyState({
              entity: 'شعبه‌ای',
              hasRecords: Boolean(branches?.length),
              hasFilters: Boolean(search.trim() || filterOrg),
            })}
            action={(search.trim() || filterOrg) ? (
              <Button variant="secondary" size="sm" onClick={() => { setSearch(''); setFilterOrg(''); }}>
                پاک کردن جستجو و فیلترها
              </Button>
            ) : null}
          />
        ) : (
          <>
          <div className="grid grid-cols-1 gap-3 lg:hidden">
            {filtered.map((b) => (
              <article key={b.id} className="rounded-card border border-border-base bg-bg-base p-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex min-w-0 items-center gap-3">
                    <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-field bg-brand-900/40 theme-icon-surface"><Building2 size={16} className="text-brand-400" /></div>
                    <div className="min-w-0"><div className="font-medium text-text-primary break-words">{b.name}</div><div className="mt-1 font-mono text-xs text-text-muted">{b.code}</div></div>
                  </div>
                  <ActionMenu items={getMenuItems(b)} />
                </div>
                <div className="mt-3 grid grid-cols-2 gap-x-3 gap-y-2 border-t border-border-base pt-3 text-xs">
                  {isSiteAdmin && <div className="col-span-2"><div className="text-text-muted">شرکت</div><div className="mt-1 text-text-primary">{b.organization_name || '—'}</div></div>}
                  <div><div className="text-text-muted">تلفن</div><div className="mt-1 font-mono text-text-primary">{b.phone || '—'}</div></div>
                  <div><div className="text-text-muted">وضعیت</div><div className="mt-1"><Badge variant={b.status === 'active' ? 'success' : 'muted'}>{b.status === 'active' ? 'فعال' : b.status === 'archived' ? 'بایگانی‌شده' : 'غیرفعال'}</Badge></div></div>
                  <div className="col-span-2"><div className="text-text-muted">منابع</div><div className="mt-1 flex flex-wrap gap-3 text-text-secondary"><span>🚗 {b.vehicles_count || 0} خودرو</span><span>📡 {b.devices_count || 0} دستگاه</span><span>👤 {b.drivers_count || 0} راننده</span></div></div>
                </div>
              </article>
            ))}
          </div>
          <div className="hidden w-full min-w-0 overflow-x-auto lg:block">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border-base">
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">نام شعبه</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">کد</th>
                  {isSiteAdmin && (
                    <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">شرکت</th>
                  )}
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">تلفن</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">منابع</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">وضعیت</th>
                  <th className="w-12"></th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((b) => (
                  <tr key={b.id} className="border-b border-border-base last:border-0 hover:bg-bg-hover transition-colors">
                    <td className="py-3 px-4">
                      <div className="flex items-center gap-3">
                        <div className="w-9 h-9 rounded-field bg-brand-900/40 theme-icon-surface flex items-center justify-center">
                          <Building2 size={16} className="text-brand-400" />
                        </div>
                        <span className="font-medium text-text-primary">{b.name}</span>
                      </div>
                    </td>
                    <td className="py-3 px-4 text-text-secondary font-mono text-xs">{b.code}</td>
                    {isSiteAdmin && (
                      <td className="py-3 px-4 text-text-secondary text-xs">{b.organization_name || '—'}</td>
                    )}
                    <td className="py-3 px-4 text-text-secondary font-mono text-xs">{b.phone || '—'}</td>
                    <td className="py-3 px-4">
                      <div className="flex items-center gap-3 text-[10px] text-text-muted">
                        <span>🚗 {b.vehicles_count || 0}</span>
                        <span>📡 {b.devices_count || 0}</span>
                        <span>👤 {b.drivers_count || 0}</span>
                      </div>
                    </td>
                    <td className="py-3 px-4">
                      <Badge variant={b.status === 'active' ? 'success' : 'muted'}>
                        {b.status === 'active' ? 'فعال' : b.status === 'archived' ? 'بایگانی‌شده' : 'غیرفعال'}
                      </Badge>
                    </td>
                    <td className="py-3 px-2">
                      <ActionMenu items={getMenuItems(b)} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          </>
        )}
      </Card>

      {/* جزئیات شعبه */}
      <Modal open={Boolean(viewBranch)} onClose={() => setViewBranch(null)} title={viewBranch ? `جزئیات شعبه: ${viewBranch.name}` : 'جزئیات شعبه'} size="md">
        {viewLoading ? (
          <div className="py-8"><LoadingSpinner /></div>
        ) : viewBranch && (
          <div className="space-y-4 text-sm">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              {[
                ['شرکت', viewBranch.organization_name],
                ['نام شعبه', viewBranch.name],
                ['کد شعبه', viewBranch.code],
                ['تلفن', viewBranch.phone],
                ['آدرس', viewBranch.address],
                ['وضعیت', viewBranch.status === 'active' ? 'فعال' : viewBranch.status === 'archived' ? 'بایگانی‌شده' : 'غیرفعال'],
              ].map(([label, value]) => (
                <div key={label} className="rounded-lg border border-border-base p-3">
                  <div className="text-xs text-text-muted">{label}</div>
                  <div className="mt-1 text-text-primary break-words">{value || '—'}</div>
                </div>
              ))}
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-center">
              {[
                ['کاربر', viewBranch.users_count],
                ['خودرو', viewBranch.vehicles_count],
                ['دستگاه', viewBranch.devices_count],
                ['راننده', viewBranch.drivers_count],
              ].map(([label, count]) => (
                <div key={label} className="rounded-lg bg-bg-base border border-border-base p-3">
                  <div className="text-xs text-text-muted">{label}</div>
                  <div className="mt-1 font-semibold text-text-primary">{count ?? 0}</div>
                </div>
              ))}
            </div>
          </div>
        )}
        <div className="flex justify-end pt-3">
          <Button variant="secondary" onClick={() => setViewBranch(null)}>بستن</Button>
        </div>
      </Modal>

      {/* تأیید بایگانی شعبه */}
      <Modal open={Boolean(archiveBranch)} onClose={() => { setArchiveBranch(null); setArchiveBranchName(''); }} title="تأیید بایگانی شعبه" size="md">
        {archiveBranch && (
          <div className="space-y-4">
            <div className="rounded-lg border border-border-base bg-bg-base p-3 text-sm">
              <p className="font-semibold text-text-primary">اطلاعات شعبه حذف نمی‌شود.</p>
              <p className="mt-2 text-text-secondary">شعبه از چرخهٔ عملیاتی خارج می‌شود، اما ارتباط آن با کاربران، خودروها، دستگاه‌ها و سوابق تاریخی حفظ خواهد شد. دسترسی مدیر شعبه نیز پس از بایگانی قطع می‌شود.</p>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-center text-sm">
              {[['کاربر', archiveBranch.users_count], ['خودرو', archiveBranch.vehicles_count], ['دستگاه', archiveBranch.devices_count], ['راننده', archiveBranch.drivers_count]].map(([label, count]) => <div key={label} className="rounded-lg border border-border-base p-3"><div className="text-xs text-text-muted">{label}</div><div className="mt-1 font-semibold">{count ?? '—'}</div></div>)}
            </div>
            <p className="text-sm">برای تأیید، نام شعبه را دقیقاً وارد کنید:</p>
            <Input value={archiveBranchName} onChange={(e) => setArchiveBranchName(e.target.value)} placeholder={archiveBranch.name} />
          </div>
        )}
        <div className="flex justify-end gap-2 pt-4">
          <Button variant="secondary" onClick={() => { setArchiveBranch(null); setArchiveBranchName(''); }}>انصراف</Button>
          <Button variant="danger" disabled={!archiveBranch || archiveBranchName.trim() !== archiveBranch.name} onClick={confirmArchiveBranch}>بایگانی شعبه</Button>
        </div>
      </Modal>

      {/* مودال افزودن/ویرایش */}
      {(isSiteAdmin || isMainUser) && (
        <Modal
          open={modalOpen}
          onClose={() => {
            setModalOpen(false);
            setEditingBranch(null);
          }}
          title={editingBranch ? 'ویرایش شعبه' : 'افزودن شعبه'}
          size="lg"
          footer={
            <>
              <Button variant="secondary" onClick={() => {
                setModalOpen(false);
                setEditingBranch(null);
              }} disabled={saving}>
                انصراف
              </Button>
              <Button type="submit" form="add-branch-form" disabled={!canSaveBranch}>
                {saving ? 'در حال ذخیره...' : 'ذخیره'}
              </Button>
            </>
          }
        >
          <Form id="add-branch-form" onSubmit={handleSubmit} className="space-y-4">
            {organizationsError && <ErrorState error={organizationsError} onRetry={refetchOrganizations} compact />}

            {isSiteAdmin && (
              <Select
                label="شرکت"
                placeholder="انتخاب کنید..."
                value={form.organization}
                onChange={(e) => setForm({ ...form, organization: e.target.value })}
                options={orgOptions}
                required
              />
            )}

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <Input
                label="نام شعبه"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                placeholder="مثلاً تهران"
                required
              />
              <Input
                label="کد شعبه"
                value={form.code}
                onChange={(e) => setForm({ ...form, code: e.target.value })}
                placeholder="مثلاً THR-01"
                required
              />
              <Input
                label="تلفن"
                icon={Phone}
                value={form.phone}
                onChange={(e) => setForm({ ...form, phone: e.target.value })}
                placeholder="۰۲۱-xxxxxxxx"
              />
              <div>
                <label className="block text-sm text-text-secondary mb-2">وضعیت</label>
                <select
                  value={form.status}
                  onChange={(e) => setForm({ ...form, status: e.target.value })}
                  className="w-full bg-bg-base border border-border-base rounded-field px-4 py-2.5 text-sm text-text-primary focus:outline-none focus:border-brand-500"
                >
                  <option value="active">فعال</option>
                  <option value="inactive">غیرفعال</option>
                </select>
              </div>
            </div>

            <Input
              label="آدرس"
              icon={MapPin}
              value={form.address}
              onChange={(e) => setForm({ ...form, address: e.target.value })}
              placeholder="آدرس کامل شعبه"
            />

          </Form>
        </Modal>
      )}

    </div>
  );
}
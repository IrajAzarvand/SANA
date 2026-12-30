import Form from '../components/Form.jsx';
import { useState, useMemo, useCallback, useRef } from 'react';
import { Search, Plus, Building2, Pencil, Archive, Eye } from 'lucide-react';
import PageHeader from '../components/PageHeader';
import Card from '../components/Card';
import Badge from '../components/Badge';
import Button from '../components/Button';
import Input from '../components/Input';
import Modal from '../components/Modal';
import ActionMenu from '../components/ActionMenu';
import LoadingSpinner from '../components/LoadingSpinner';
import EmptyState from '../components/EmptyState';
import { getListEmptyState } from '../utils/listEmptyState';
import ErrorState from '../components/ErrorState';
import { useAuth } from '../context/AuthContext';
import { organizationsAPI, branchesAPI } from '../api/services/organizations';
import { subscriptionsAPI } from '../api/services/subscriptions';
import { usersAPI, vehiclesAPI, devicesAPI } from '../api/services/fleet';
import { useApi } from '../hooks/useApi';
import { fetchAllPages } from '../utils/fetchAllPages';
import { getApiErrorMessages } from '../utils/apiErrorMessage.js';


export default function Companies() {
  const [search, setSearch] = useState('');
  const [modalOpen, setModalOpen] = useState(false);
  const [editingOrganization, setEditingOrganization] = useState(null);
  const [detailOrganization, setDetailOrganization] = useState(null);
  const [detailBranches, setDetailBranches] = useState([]);
  const [detailSubscriptions, setDetailSubscriptions] = useState([]);
  const [detailUsers, setDetailUsers] = useState([]);
  const [detailVehicles, setDetailVehicles] = useState([]);
  const [detailDevices, setDetailDevices] = useState([]);
  const [detailHistory, setDetailHistory] = useState([]);
  const [detailHistoryLoading, setDetailHistoryLoading] = useState(false);
  const [detailHistoryError, setDetailHistoryError] = useState(null);
  const [detailHistoryNextPage, setDetailHistoryNextPage] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailOrganizationError, setDetailOrganizationError] = useState(null);
  const [detailSectionLoading, setDetailSectionLoading] = useState({});
  const [detailErrors, setDetailErrors] = useState({});
  const detailRequestIdRef = useRef(0);
  const [deleteOrganization, setDeleteOrganization] = useState(null);
  const [deleteName, setDeleteName] = useState('');
  const [form, setForm] = useState({
    name: '', code: '', registration_number: '', economy_code: '',
    phone: '', email: '', address: '', website: '', status: 'active',
  });
  const [saving, setSaving] = useState(false);
  const [mapMatchingSaving, setMapMatchingSaving] = useState(false);
  const [branchFormOpen, setBranchFormOpen] = useState(false);
  const [branchSaving, setBranchSaving] = useState(false);
  const [branchForm, setBranchForm] = useState({
    name: '', code: '', phone: '', address: '',
  });

  const { isSiteAdmin } = useAuth();

  // دریافت سازمان‌ها از API
  const fetchOrganizations = useCallback(async () => {
    return fetchAllPages(organizationsAPI.list);
  }, []);

  const { data: organizations, loading, error, refetch } =
    useApi(fetchOrganizations, []);

  // فیلتر
  const filtered = useMemo(() => {
    if (!organizations) return [];
    if (!search) return organizations;
    return organizations.filter((o) =>
      o.name.includes(search) ||
      o.code.includes(search) ||
      (o.phone && o.phone.includes(search))
    );
  }, [organizations, search]);

  const closeCompanyModal = () => {
    setModalOpen(false);
    setEditingOrganization(null);
    setForm({ name: '', code: '', registration_number: '', economy_code: '', phone: '', email: '', address: '', website: '', status: 'active' });
  };

  // افزودن سازمان
  const handleAdd = async (e) => {
    e.preventDefault();
    setSaving(true);
    try {
      if (editingOrganization) {
        const payload = isSiteAdmin ? form : {
          name: form.name,
          registration_number: form.registration_number,
          economy_code: form.economy_code,
          phone: form.phone,
          email: form.email,
          address: form.address,
          website: form.website,
        };
        await organizationsAPI.patch(editingOrganization.id, payload);
      } else {
        await organizationsAPI.create(form);
      }
      setModalOpen(false);
      setEditingOrganization(null);
      setForm({
        name: '', code: '', registration_number: '', economy_code: '',
        phone: '', email: '', address: '', website: '', status: 'active',
      });
      refetch();
    } catch (err) {
      console.error('Error adding organization:', err);
      alert('خطا در افزودن شرکت:\n' + getApiErrorMessages(err).join('\n'));
    } finally {
      setSaving(false);
    }
  };

  // حذف سازمان با تأیید آگاهانه
  const handleDelete = async (org) => {
    setDeleteName('');
    try {
      const details = await organizationsAPI.get(org.id);
      setDeleteOrganization(details);
    } catch (err) {
      console.error('Unable to load organization deletion details:', err);
      setDeleteOrganization(null);
      alert('دریافت اطلاعات وابستگی‌های شرکت ناموفق بود. برای جلوگیری از حذف با اطلاعات ناقص، حذف انجام نشد. لطفاً دوباره تلاش کنید.');
    }
  };

  const confirmDeleteOrganization = async () => {
    if (!deleteOrganization || deleteName.trim() !== deleteOrganization.name) return;
    try {
      await organizationsAPI.archive(deleteOrganization.id);
      setDeleteOrganization(null);
      setDeleteName('');
      refetch();
    } catch (err) {
      console.error('Error deleting organization:', err);
      alert('آرشیو شرکت ناموفق بود. لطفاً دوباره تلاش کنید.');
    }
  };

  const organizationSectionLoaders = {
    branches: (org) => fetchAllPages(branchesAPI.list, { organization: org.id }),
    subscriptions: (org) => fetchAllPages(subscriptionsAPI.list, { organization: org.id }),
    users: (org) => fetchAllPages(usersAPI.list, { organization: org.id }),
    vehicles: (org) => fetchAllPages(vehiclesAPI.list, { organization: org.id }),
    devices: (org) => fetchAllPages(devicesAPI.list, { organization: org.id }),
  };
  const organizationSectionSetters = {
    branches: setDetailBranches,
    subscriptions: setDetailSubscriptions,
    users: setDetailUsers,
    vehicles: setDetailVehicles,
    devices: setDetailDevices,
  };

  const loadOrganizationSection = async (org, section, requestId) => {
    const loader = organizationSectionLoaders[section];
    const setter = organizationSectionSetters[section];
    if (!loader || !setter) return;

    setDetailSectionLoading((current) => ({ ...current, [section]: true }));
    setDetailErrors((current) => ({ ...current, [section]: null }));
    try {
      const result = await loader(org);
      if (requestId !== detailRequestIdRef.current) return;
      const data = section === 'branches'
        ? result.filter((branch) => Number(branch.organization) === Number(org.id))
        : result;
      setter(data);
    } catch (err) {
      if (requestId !== detailRequestIdRef.current) return;
      console.error(`Error loading organization ${section}:`, err);
      setDetailErrors((current) => ({ ...current, [section]: 'دریافت این فهرست ناموفق بود.' }));
    } finally {
      if (requestId === detailRequestIdRef.current) {
        setDetailSectionLoading((current) => ({ ...current, [section]: false }));
      }
    }
  };

  const loadOrganizationCore = async (org, requestId) => {
    setDetailLoading(true);
    setDetailOrganizationError(null);
    try {
      const details = await organizationsAPI.get(org.id);
      if (requestId === detailRequestIdRef.current) setDetailOrganization(details);
    } catch (err) {
      if (requestId !== detailRequestIdRef.current) return;
      console.error('Error loading organization core details:', err);
      setDetailOrganizationError('دریافت اطلاعات اصلی شرکت ناموفق بود.');
    } finally {
      if (requestId === detailRequestIdRef.current) setDetailLoading(false);
    }
  };

  const retryOrganizationSection = (org, section) => {
    const requestId = detailRequestIdRef.current;
    loadOrganizationSection(org, section, requestId);
  };

  const retryOrganizationCore = (org) => {
    const requestId = detailRequestIdRef.current;
    loadOrganizationCore(org, requestId);
  };

  const loadOrganizationHistory = async (org, requestId, append = false) => {
    if (append && !detailHistoryNextPage) return;
    setDetailHistoryLoading(true);
    setDetailHistoryError(null);
    try {
      const page = append ? detailHistoryNextPage : 1;
      const result = await organizationsAPI.history(org.id, page);
      if (requestId !== detailRequestIdRef.current) return;
      const events = Array.isArray(result) ? result : result?.results || [];
      setDetailHistory((current) => append ? [...current, ...events] : events);
      const nextPageMatch = typeof result?.next === 'string' ? result.next.match(/[?&]page=(\d+)/) : null;
      setDetailHistoryNextPage(nextPageMatch ? Number(nextPageMatch[1]) : null);
    } catch (err) {
      if (requestId !== detailRequestIdRef.current) return;
      console.error('Error loading organization audit history:', err);
      setDetailHistoryError('دریافت تاریخچه فعالیت‌های شرکت ناموفق بود.');
    } finally {
      if (requestId === detailRequestIdRef.current) setDetailHistoryLoading(false);
    }
  };

  const handleViewOrganization = (org) => {
    setBranchFormOpen(false);
    setBranchForm({ name: '', code: '', phone: '', address: '' });
    const requestId = detailRequestIdRef.current + 1;
    detailRequestIdRef.current = requestId;
    setDetailOrganization(org);
    setDetailOrganizationError(null);
    setDetailSectionLoading(Object.fromEntries(Object.keys(organizationSectionLoaders).map((key) => [key, true])));
    setDetailErrors({});
    setDetailBranches([]);
    setDetailSubscriptions([]);
    setDetailUsers([]);
    setDetailVehicles([]);
    setDetailDevices([]);
    setDetailHistory([]);
    setDetailHistoryNextPage(null);
    loadOrganizationCore(org, requestId);
    loadOrganizationHistory(org, requestId);
    Object.keys(organizationSectionLoaders).forEach((section) => {
      loadOrganizationSection(org, section, requestId);
    });
  };

  const handleToggleOrganizationMapMatching = async () => {
    if (!isSiteAdmin || !detailOrganization || mapMatchingSaving) return;
    const enabled = !detailOrganization.map_matching_enabled;
    const prompt = enabled
      ? 'تطبیق نقشه برای تمام کاربران این شرکت و شعب آن فعال شود؟'
      : 'تطبیق نقشه برای تمام کاربران این شرکت و شعب آن غیرفعال شود؟ نشست‌های فعال نقشه این شرکت نیز متوقف می‌شوند.';
    if (!window.confirm(prompt)) return;

    setMapMatchingSaving(true);
    try {
      const result = await organizationsAPI.setMapMatchingPermission(detailOrganization.id, enabled);
      setDetailOrganization((current) => current ? { ...current, ...result } : current);
      await refetch();
    } catch (error) {
      window.alert(error?.response?.data?.detail || 'تغییر مجوز تطبیق نقشه انجام نشد.');
    } finally {
      setMapMatchingSaving(false);
    }
  };

  const handleCreateBranch = async (event) => {
    event.preventDefault();
    if (!detailOrganization || !isSiteAdmin || detailOrganization.status !== 'active') return;

    setBranchSaving(true);
    try {
      await branchesAPI.create({
        ...branchForm,
        organization: detailOrganization.id,
        status: 'active',
      });
      setBranchForm({ name: '', code: '', phone: '', address: '' });
      setBranchFormOpen(false);
      const requestId = detailRequestIdRef.current;
      await Promise.all([
        loadOrganizationCore(detailOrganization, requestId),
        loadOrganizationSection(detailOrganization, 'branches', requestId),
        loadOrganizationHistory(detailOrganization, requestId),
        refetch(),
      ]);
    } catch (err) {
      console.error('Error creating organization branch:', err);
      alert(getApiErrorMessages(err).join('\n') || 'ثبت شعبه ناموفق بود. لطفاً دوباره تلاش کنید.');
    } finally {
      setBranchSaving(false);
    }
  };

  const closeOrganizationDetails = () => {
    setBranchFormOpen(false);
    setBranchForm({ name: '', code: '', phone: '', address: '' });
    detailRequestIdRef.current += 1;
    setDetailOrganization(null);
    setDetailOrganizationError(null);
    setDetailLoading(false);
    setDetailSectionLoading({});
    setDetailErrors({});
    setDetailHistory([]);
    setDetailHistoryNextPage(null);
    setDetailHistoryError(null);
    setDetailHistoryLoading(false);
  };

  const renderSectionFallback = (section) => {
    if (detailSectionLoading[section]) {
      return <p className="text-text-muted py-2">در حال دریافت اطلاعات...</p>;
    }
    if (detailErrors[section]) {
      return (
        <div className="space-y-2 py-2">
          <p className="text-red-500">{detailErrors[section]}</p>
          <Button variant="secondary" size="sm" onClick={() => retryOrganizationSection(detailOrganization, section)}>
            تلاش مجدد
          </Button>
        </div>
      );
    }
    return null;
  };

  const getMenuItems = (org) => {
    const items = [];

    if (isSiteAdmin) {
      if (org.status === 'archived') {
        items.push({
          label: 'بازگردانی از بایگانی',
          icon: Eye,
          onClick: async () => {
            try {
              await organizationsAPI.restore(org.id);
              refetch();
            } catch (err) {
              console.error('Error restoring organization:', err);
              alert('بازگردانی شرکت ناموفق بود. لطفاً دوباره تلاش کنید.');
            }
          },
        });
      } else {
        items.push({
          label: 'ویرایش',
          icon: Pencil,
          onClick: () => {
            setEditingOrganization(org);
            setForm({
              name: org.name || '',
              code: org.code || '',
              registration_number: org.registration_number || '',
              economy_code: org.economy_code || '',
              phone: org.phone || '',
              email: org.email || '',
              address: org.address || '',
              website: org.website || '',
              status: org.status || 'active',
            });
            setModalOpen(true);
          },
        });
        items.push({ label: 'جزئیات', icon: Eye, onClick: () => handleViewOrganization(org) });
        items.push({
          label: 'آرشیو شرکت',
          icon: Archive,
          variant: 'danger',
          onClick: () => handleDelete(org),
        });
      }
    } else {
      items.push({
        label: 'ویرایش مشخصات شرکت',
        icon: Pencil,
        onClick: () => {
          setEditingOrganization(org);
          setForm({
            name: org.name || '',
            code: org.code || '',
            registration_number: org.registration_number || '',
            economy_code: org.economy_code || '',
            phone: org.phone || '',
            email: org.email || '',
            address: org.address || '',
            website: org.website || '',
            status: org.status || 'active',
          });
          setModalOpen(true);
        },
      });
      items.push({ label: 'مشاهده جزئیات', icon: Eye, onClick: () => handleViewOrganization(org) });
    }

    return items;
  };

  if (loading) {
    return (
      <div className="space-y-6">
        <PageHeader title="شرکت‌ها" subtitle="در حال بارگذاری..." />
        <Card><LoadingSpinner /></Card>
      </div>
    );
  }

  if (error) {
    return (
      <div className="space-y-6">
        <PageHeader title="شرکت‌ها" subtitle="خطا در دریافت اطلاعات" />
        <Card><ErrorState error={error} onRetry={refetch} /></Card>
      </div>
    );
  }

  return (
    <div className="space-y-6">

      <PageHeader
        title="شرکت‌ها"
        subtitle={`مدیریت شرکت‌های مشتری سامانه سانا — ${filtered.length} شرکت`}
        actions={
          isSiteAdmin ? (
            <Button icon={Plus} onClick={() => {
                setEditingOrganization(null);
                setForm({ name: '', code: '', registration_number: '', economy_code: '', phone: '', email: '', address: '', website: '', status: 'active' });
                setModalOpen(true);
              }}>
              افزودن شرکت
            </Button>
          ) : null
        }
      />

      <Card>
        <Input
          icon={Search}
          placeholder="جستجوی نام، کد یا تلفن شرکت..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </Card>

      <Card>
        {filtered.length === 0 ? (
          <EmptyState
            icon={Building2}
            {...getListEmptyState({
              entity: 'شرکتی',
              hasRecords: Boolean(organizations?.length),
              hasFilters: Boolean(search.trim()),
            })}
            action={search.trim() ? (
              <Button variant="secondary" size="sm" onClick={() => setSearch('')}>
                پاک کردن جستجو
              </Button>
            ) : null}
          />
        ) : (
          <>
          <div className="grid grid-cols-1 gap-3 lg:hidden">
            {/* eslint-disable-next-line react-hooks/refs -- getMenuItems returns click callbacks; ref reads occur only after a user click. */}
            {filtered.map((c) => (
              <article key={c.id} className="rounded-card border border-border-base bg-bg-base p-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex min-w-0 items-center gap-3">
                    <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-field bg-brand-900/40 theme-icon-surface"><Building2 size={16} className="text-brand-400" /></div>
                    <div className="min-w-0"><div className="font-medium text-text-primary break-words">{c.name}</div><div className="mt-1 font-mono text-xs text-text-muted">{c.code}</div></div>
                  </div>
                  <ActionMenu items={getMenuItems(c)} />
                </div>
                <div className="mt-3 grid grid-cols-2 gap-x-3 gap-y-2 border-t border-border-base pt-3 text-xs">
                  <div><div className="text-text-muted">تلفن</div><div className="mt-1 font-mono text-text-primary">{c.phone || '—'}</div></div>
                  <div><div className="text-text-muted">وضعیت</div><div className="mt-1"><Badge variant={c.status === 'active' ? 'success' : 'muted'}>{c.status === 'active' ? 'فعال' : c.status === 'archived' ? 'بایگانی‌شده' : c.status === 'suspended' ? 'تعلیق‌شده' : 'وضعیت نامشخص'}</Badge></div></div>
                  <div className="col-span-2"><div className="text-text-muted">منابع</div><div className="mt-1 flex flex-wrap gap-3 text-text-secondary"><span>🏢 {c.branches_count || 0} شعبه</span><span>🚗 {c.vehicles_count || 0} خودرو</span><span>📡 {c.devices_count || 0} دستگاه</span></div></div>
                </div>
              </article>
            ))}
          </div>
          <div className="hidden w-full min-w-0 overflow-x-auto lg:block">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border-base">
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">نام شرکت</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">کد</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">تلفن</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">منابع</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">وضعیت</th>
                  <th className="w-12"></th>
                </tr>
              </thead>
              <tbody>
                {/* eslint-disable-next-line react-hooks/refs -- getMenuItems returns click callbacks; ref reads occur only after a user click. */}
                {filtered.map((c) => (
                  <tr key={c.id} className="border-b border-border-base last:border-0 hover:bg-bg-hover transition-colors">
                    <td className="py-3 px-4">
                      <div className="flex items-center gap-3">
                        <div className="w-9 h-9 rounded-field bg-brand-900/40 theme-icon-surface flex items-center justify-center">
                          <Building2 size={16} className="text-brand-400" />
                        </div>
                        <span className="font-medium text-text-primary">{c.name}</span>
                      </div>
                    </td>
                    <td className="py-3 px-4 text-text-secondary font-mono text-xs">{c.code}</td>
                    <td className="py-3 px-4 text-text-secondary font-mono text-xs">{c.phone || '—'}</td>
                    <td className="py-3 px-4">
                      <div className="flex items-center gap-3 text-[10px] text-text-muted">
                        <span>🏢 {c.branches_count || 0}</span>
                        <span>🚗 {c.vehicles_count || 0}</span>
                        <span>📡 {c.devices_count || 0}</span>
                      </div>
                    </td>
                    <td className="py-3 px-4">
                      <Badge variant={c.status === 'active' ? 'success' : 'muted'}>
                        {c.status === 'active' ? 'فعال' : c.status === 'archived' ? 'بایگانی‌شده' : c.status === 'suspended' ? 'تعلیق‌شده' : 'وضعیت نامشخص'}
                      </Badge>
                    </td>
                    <td className="py-3 px-2">
                      <ActionMenu items={getMenuItems(c)} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          </>
        )}
      </Card>

      {/* جزئیات شرکت */}
      <Modal open={Boolean(detailOrganization)} onClose={closeOrganizationDetails} title={detailOrganization ? `جزئیات شرکت: ${detailOrganization.name}` : 'جزئیات شرکت'} size="lg">
        {detailOrganization && (
          <div className="space-y-4 text-sm">
            {(detailLoading || detailOrganizationError) && (
              <div className="rounded-lg border border-border-base p-3 space-y-2">
                {detailLoading && <LoadingSpinner />}
                {detailOrganizationError && (
                  <>
                    <p className="text-red-500">{detailOrganizationError}</p>
                    <Button variant="secondary" size="sm" onClick={() => retryOrganizationCore(detailOrganization)}>تلاش مجدد</Button>
                  </>
                )}
              </div>
            )}
            {isSiteAdmin && (
              <section className="rounded-lg border border-border-base p-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="min-w-0">
                    <h4 className="font-medium text-text-primary">مجوز تطبیق نقشه</h4>
                    <p className="mt-1 text-xs text-text-muted">
                      این مجوز برای مدیر شرکت و تمام مدیران شعب آن مشترک است. با غیرفعال‌سازی، نشست‌های فعال نقشه شرکت متوقف می‌شوند؛ سوابق قبلی حفظ می‌شوند.
                    </p>
                    <p className="mt-2 text-xs text-text-secondary">
                      وضعیت فعلی: {detailOrganization.map_matching_enabled ? 'فعال' : 'غیرفعال'}
                    </p>
                  </div>
                  <Button
                    size="sm"
                    variant={detailOrganization.map_matching_enabled ? 'danger' : 'secondary'}
                    disabled={mapMatchingSaving || detailOrganization.status === 'archived'}
                    onClick={handleToggleOrganizationMapMatching}
                  >
                    {mapMatchingSaving ? 'در حال ذخیره...' : detailOrganization.map_matching_enabled ? 'غیرفعال‌سازی' : 'فعال‌سازی'}
                  </Button>
                </div>
              </section>
            )}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              {[
                ['کد شرکت', detailOrganization.code],
                ['شماره ثبت', detailOrganization.registration_number],
                ['کد اقتصادی', detailOrganization.economy_code],
                ['تلفن', detailOrganization.phone],
                ['ایمیل', detailOrganization.email],
                ['وب‌سایت', detailOrganization.website],
                ['وضعیت', detailOrganization.status === 'active' ? 'فعال' : detailOrganization.status === 'archived' ? 'بایگانی‌شده' : detailOrganization.status === 'suspended' ? 'تعلیق‌شده' : 'وضعیت نامشخص'],
                ['آدرس', detailOrganization.address],
              ].map(([label, value]) => <div key={label} className="rounded-lg border border-border-base p-3"><div className="text-xs text-text-muted">{label}</div><div className="mt-1 text-text-primary break-words">{value || '—'}</div></div>)}
            </div>
            <div className="rounded-lg border border-border-base p-3">
              <div className="flex items-center justify-between gap-3">
                <h4 className="font-medium">تاریخچه فعالیت‌های شرکت و شعب</h4>
                <Button size="sm" variant="secondary" disabled={detailHistoryLoading} onClick={() => loadOrganizationHistory(detailOrganization, detailRequestIdRef.current)}>بروزرسانی</Button>
              </div>
              {detailHistoryLoading && <p className="mt-3 text-text-muted">در حال دریافت تاریخچه...</p>}
              {detailHistoryError && <p role="alert" className="mt-3 text-danger">{detailHistoryError}</p>}
              {!detailHistoryLoading && !detailHistoryError && detailHistory.length === 0 && <p className="mt-3 text-text-muted">هنوز رویدادی ثبت نشده است.</p>}
              <ol className="mt-3 space-y-3">
                {detailHistory.map((event) => (
                  <li key={event.id} className="border-r-2 border-border-base pr-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <strong>{event.event_type_label || event.event_type} — {event.entity_label}</strong>
                      <time className="text-xs text-text-muted" dateTime={event.created_at}>{new Date(event.created_at).toLocaleString('fa-IR')}</time>
                    </div>
                    <p className="mt-1 text-xs text-text-muted">{({ organization: 'شرکت', branch: 'شعبه', contract: 'قرارداد', payment: 'پرداخت', device: 'دستگاه', user: 'کاربر' })[event.entity_type] || 'رویداد'} · انجام‌دهنده: {event.actor_name || '—'}</p>
                    {event.reason && <p className="mt-1 text-sm text-text-secondary">دلیل: {event.reason}</p>}
                    {event.changes && Object.keys(event.changes).length > 0 && (
                      <details className="mt-2 text-xs">
                        <summary className="cursor-pointer text-text-secondary">مشاهده جزئیات تغییرات</summary>
                        <pre className="mt-2 overflow-x-auto rounded bg-bg-base p-2 text-text-muted" dir="ltr">{JSON.stringify(event.changes, null, 2)}</pre>
                      </details>
                    )}
                  </li>
                ))}
              </ol>
              {detailHistoryNextPage && (
                <div className="mt-3 flex justify-center">
                  <Button size="sm" variant="secondary" disabled={detailHistoryLoading} onClick={() => loadOrganizationHistory(detailOrganization, detailRequestIdRef.current, true)}>
                    {detailHistoryLoading ? 'در حال دریافت...' : 'نمایش رویدادهای قدیمی‌تر'}
                  </Button>
                </div>
              )}
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2">
              {[['شعبه', detailOrganization.branches_count], ['کاربر', detailOrganization.users_count], ['قرارداد', detailOrganization.subscriptions_count], ['خودرو', detailOrganization.vehicles_count], ['دستگاه', detailOrganization.devices_count], ['راننده', detailOrganization.drivers_count], ['نوع خودرو', detailOrganization.vehicle_types_count]].map(([label, count]) => <div key={label} className="rounded-lg bg-bg-base border border-border-base p-3 text-center"><div className="text-text-muted text-xs">{label}</div><div className="mt-1 font-semibold text-text-primary">{count ?? 0}</div></div>)}
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div className="rounded-lg border border-border-base p-3">
                <h4 className="font-medium mb-2">کاربران شرکت ({detailOrganization.users_count ?? detailUsers.length}) — نمایش {detailUsers.length} مورد</h4>
                {detailSectionLoading.users || detailErrors.users ? renderSectionFallback('users') : detailUsers.length ? <ul className="space-y-1 max-h-52 overflow-y-auto">{detailUsers.map((user) => <li key={user.id} className="flex flex-wrap justify-between gap-2 border-b last:border-0 border-border-base py-1"><span>{user.full_name || user.username}</span><span className="text-text-muted">{user.branch_name || user.role || '—'}</span></li>)}</ul> : <p className="text-text-muted">کاربری ثبت نشده است.</p>}
              </div>
              <div className="rounded-lg border border-border-base p-3">
                <h4 className="font-medium mb-2">خودروها ({detailOrganization.vehicles_count ?? detailVehicles.length}) — نمایش {detailVehicles.length} مورد</h4>
                {detailSectionLoading.vehicles || detailErrors.vehicles ? renderSectionFallback('vehicles') : detailVehicles.length ? <ul className="space-y-1 max-h-52 overflow-y-auto">{detailVehicles.map((vehicle) => <li key={vehicle.id} className="flex flex-wrap justify-between gap-2 border-b last:border-0 border-border-base py-1"><span data-latin-digits="true">{vehicle.plate}</span><span className="text-text-muted">{vehicle.vehicle_type_name || vehicle.branch_name || '—'}</span></li>)}</ul> : <p className="text-text-muted">خودرویی ثبت نشده است.</p>}
              </div>
              <div className="rounded-lg border border-border-base p-3 md:col-span-2">
                <h4 className="font-medium mb-2">دستگاه‌ها ({detailOrganization.devices_count ?? detailDevices.length}) — نمایش {detailDevices.length} مورد</h4>
                {detailSectionLoading.devices || detailErrors.devices ? renderSectionFallback('devices') : detailDevices.length ? <ul className="space-y-1 max-h-52 overflow-y-auto">{detailDevices.map((device) => <li key={device.id} className="flex flex-wrap justify-between gap-2 border-b last:border-0 border-border-base py-1"><span data-latin-digits="true" className="font-mono">{device.imei}</span><span className="text-text-muted">{device.device_model_name || device.device_model_manufacturer || (device.vehicle_plate ? <span data-latin-digits="true">{device.vehicle_plate}</span> : '—')}</span></li>)}</ul> : <p className="text-text-muted">دستگاهی ثبت نشده است.</p>}
              </div>
            </div>
            <div className="rounded-lg border border-border-base p-3">
              <h4 className="font-medium mb-2">قراردادهای شرکت ({detailOrganization.subscriptions_count ?? detailSubscriptions.length}) — نمایش {detailSubscriptions.length} مورد</h4>
              {detailSectionLoading.subscriptions || detailErrors.subscriptions ? renderSectionFallback('subscriptions') : detailSubscriptions.length ? <ul className="space-y-1">{detailSubscriptions.map((subscription) => <li key={subscription.id} className="flex flex-wrap justify-between gap-2 border-b last:border-0 border-border-base py-2"><span>{subscription.contract_number}</span><span className="text-text-muted">{subscription.status} · {subscription.end_date || '—'}</span></li>)}</ul> : <p className="text-text-muted">قراردادی ثبت نشده است.</p>}
            </div>
            <div className="rounded-lg border border-border-base p-3">
              <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                <h4 className="font-medium">شعب شرکت ({detailOrganization.branches_count ?? detailBranches.length}) — نمایش {detailBranches.length} مورد</h4>
                {isSiteAdmin && detailOrganization.status === 'active' && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => setBranchFormOpen((open) => !open)}
                  >
                    <Plus size={14} />
                    افزودن شعبه
                  </Button>
                )}
              </div>
              {detailSectionLoading.branches || detailErrors.branches ? renderSectionFallback('branches') : detailBranches.length ? <ul className="space-y-1">{detailBranches.map((branch) => <li key={branch.id} className="flex justify-between gap-2 border-b last:border-0 border-border-base py-1"><span>{branch.name}</span><span className="text-text-muted">{branch.code}</span></li>)}</ul> : <p className="text-text-muted">شعبه‌ای ثبت نشده است.</p>}
              {branchFormOpen && isSiteAdmin && detailOrganization.status === 'active' && (
                <Form onSubmit={handleCreateBranch} className="mt-4 space-y-3 border-t border-border-base pt-4">
                  <Input label="نام شعبه" value={branchForm.name} onChange={(event) => setBranchForm((current) => ({ ...current, name: event.target.value }))} required />
                  <Input label="کد شعبه" value={branchForm.code} onChange={(event) => setBranchForm((current) => ({ ...current, code: event.target.value }))} required />
                  <Input label="تلفن" value={branchForm.phone} onChange={(event) => setBranchForm((current) => ({ ...current, phone: event.target.value }))} />
                  <Input label="آدرس" value={branchForm.address} onChange={(event) => setBranchForm((current) => ({ ...current, address: event.target.value }))} />
                  <div className="flex justify-end gap-2">
                    <Button type="button" variant="secondary" disabled={branchSaving} onClick={() => setBranchFormOpen(false)}>انصراف</Button>
                    <Button type="submit" disabled={branchSaving}>{branchSaving ? 'در حال ثبت...' : 'ثبت شعبه'}</Button>
                  </div>
                </Form>
              )}
            </div>
            <p className="text-xs text-text-muted">آرشیو شرکت هیچ سابقه‌ای را حذف نمی‌کند؛ برای بازگشت شرکت به چرخه فعال، مدیر سایت می‌تواند آن را از بایگانی بازیابی کند.</p>
          </div>
        )}
      </Modal>

      {/* تأیید آرشیو شرکت */}
      <Modal open={Boolean(deleteOrganization)} onClose={() => { setDeleteOrganization(null); setDeleteName(''); }} title="تأیید آرشیو شرکت" size="lg">
        {deleteOrganization && (
          <div className="space-y-4">
            <div className="rounded-lg border border-amber-500/40 bg-amber-500/5 p-3 text-sm">
              <p className="font-semibold text-amber-500">شرکت از چرخه فعال خارج و به بایگانی منتقل می‌شود.</p>
              <p className="mt-2">با آرشیو «{deleteOrganization.name}»، هیچ‌یک از شعب، قراردادها، خودروها، دستگاه‌ها، رانندگان، انواع خودرو، کاربران یا سوابق مالی و عملیاتی حذف نمی‌شوند. شرکت از فهرست فعال خارج می‌شود و فقط مدیر سایت می‌تواند آن را بازگردانی کند.</p>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2 text-center text-sm">
              {[['شعبه', deleteOrganization.branches_count], ['قرارداد', deleteOrganization.subscriptions_count], ['خودرو', deleteOrganization.vehicles_count], ['دستگاه', deleteOrganization.devices_count], ['راننده', deleteOrganization.drivers_count], ['نوع خودرو', deleteOrganization.vehicle_types_count], ['کاربر', deleteOrganization.users_count]].map(([label, count]) => <div key={label} className="rounded-lg border border-border-base p-3"><div className="text-xs text-text-muted">{label}</div><div className="mt-1 font-semibold">{count ?? '—'}</div></div>)}
            </div>
            <p className="text-sm">برای تأیید، نام شرکت را دقیقاً وارد کنید:</p>
            <Input value={deleteName} onChange={(e) => setDeleteName(e.target.value)} placeholder={deleteOrganization.name} />
          </div>
        )}
        <div className="flex justify-end gap-2 pt-4">
          <Button variant="secondary" onClick={() => { setDeleteOrganization(null); setDeleteName(''); }}>انصراف</Button>
          <Button disabled={!deleteOrganization || deleteName.trim() !== deleteOrganization.name} onClick={confirmDeleteOrganization}>انتقال به بایگانی</Button>
        </div>
      </Modal>

      {/* مودال ثبت و ویرایش مشخصات شرکت */}
      {modalOpen && (
        <Modal
          open={modalOpen}
          onClose={closeCompanyModal}
          title={editingOrganization ? 'ویرایش شرکت' : 'افزودن شرکت'}
          size="lg"
          footer={
            <>
              <Button variant="secondary" onClick={closeCompanyModal} disabled={saving}>
                انصراف
              </Button>
              <Button type="submit" form="add-company-form" disabled={saving}>
                {saving ? 'در حال ذخیره...' : (editingOrganization ? 'ذخیره تغییرات' : 'ذخیره')}
              </Button>
            </>
          }
        >
          <Form id="add-company-form" onSubmit={handleAdd} className="space-y-4">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <Input
                label="نام شرکت"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                placeholder="نام کامل شرکت"
                required
              />
              {isSiteAdmin && (
                <Input
                  label="کد شرکت"
                  value={form.code}
                  onChange={(e) => setForm({ ...form, code: e.target.value })}
                  placeholder="مثلاً SMP-001"
                  required
                />
              )}
              <Input
                label="شماره ثبت"
                value={form.registration_number}
                onChange={(e) => setForm({ ...form, registration_number: e.target.value })}
              />
              <Input
                label="کد اقتصادی"
                value={form.economy_code}
                onChange={(e) => setForm({ ...form, economy_code: e.target.value })}
              />
              <Input
                label="تلفن"
                value={form.phone}
                onChange={(e) => setForm({ ...form, phone: e.target.value })}
                placeholder="۰۲۱-xxxxxxxx"
              />
              <Input
                label="ایمیل"
                value={form.email}
                onChange={(e) => setForm({ ...form, email: e.target.value })}
                placeholder="info@example.com"
              />
            </div>
            <Input
              label="آدرس"
              value={form.address}
              onChange={(e) => setForm({ ...form, address: e.target.value })}
              placeholder="آدرس کامل"
            />
            <Input
              label="وب‌سایت"
              value={form.website}
              onChange={(e) => setForm({ ...form, website: e.target.value })}
              placeholder="https://example.com"
            />
            {isSiteAdmin && editingOrganization && (
              <div>
                <label htmlFor="organization-status" className="mb-1 block text-sm font-medium text-text-secondary">وضعیت شرکت</label>
                <select
                  id="organization-status"
                  value={form.status}
                  onChange={(e) => setForm({ ...form, status: e.target.value })}
                  className="w-full rounded-field border border-border-base bg-bg-base px-3 py-2 text-sm text-text-primary"
                >
                  <option value="active">فعال</option>
                  <option value="suspended">تعلیق‌شده</option>
                </select>
              </div>
            )}
          </Form>
        </Modal>
      )}

    </div>
  );
}
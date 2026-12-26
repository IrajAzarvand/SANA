import Form from '../components/Form.jsx';
import { useState, useMemo, useCallback, useEffect } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Search, Plus, Truck, Pencil, Archive, Eye, RotateCcw, Link2 } from 'lucide-react';
import PageHeader from '../components/PageHeader';
import Card from '../components/Card';
import Badge from '../components/Badge';
import Button from '../components/Button';
import Input from '../components/Input';
import Select from '../components/Select';
import Modal from '../components/Modal';
import EmptyState from '../components/EmptyState';
import ActionMenu from '../components/ActionMenu';
import LoadingSpinner from '../components/LoadingSpinner';
import ErrorState from '../components/ErrorState';
import { getListEmptyState } from '../utils/listEmptyState';
import { useAuth } from '../context/AuthContext';
import { vehiclesAPI, vehicleTypesAPI, driverVehicleAssignmentsAPI, usersAPI } from '../api/services/fleet';
import { formatJalaliDateTime } from '../utils/dateUtils';
import { branchesAPI, organizationsAPI } from '../api/services/organizations';
import { useApi } from '../hooks/useApi';
import { fetchAllPages } from '../utils/fetchAllPages';
import { getApiErrorMessage, getApiErrorMessages } from '../utils/apiErrorMessage.js';

const deviceStatusMap = {
  active: { label: 'سرویس فعال', variant: 'success' },
  offline: { label: 'سرویس غیرفعال', variant: 'neutral' },
  none: { label: 'بدون دستگاه', variant: 'neutral' },
};

function normalizePlateSearch(value) {
  return String(value || '')
    .normalize('NFKC')
    .replace(/[۰-۹]/g, (digit) => String(digit.charCodeAt(0) - 0x06f0))
    .replace(/[٠-٩]/g, (digit) => String(digit.charCodeAt(0) - 0x0660))
    .replace(/ي/g, 'ی')
    .replace(/ك/g, 'ک')
    .replace(/[\s‐‑‒–—-]/g, '')
    .toLocaleLowerCase('fa-IR');
}

export default function Vehicles() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [search, setSearch] = useState('');
  const [filterBranch, setFilterBranch] = useState(() => searchParams.get('branch') || '');
  const [filterType, setFilterType] = useState('');
  const [filterDeviceStatus, setFilterDeviceStatus] = useState('');
  const [showArchived, setShowArchived] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [editingVehicle, setEditingVehicle] = useState(null);
  const [saving, setSaving] = useState(false);
  const [assignmentHistoryVehicle, setAssignmentHistoryVehicle] = useState(null);
  const [vehicleAssignments, setVehicleAssignments] = useState([]);
  const [assignmentHistoryLoading, setAssignmentHistoryLoading] = useState(false);
  const [assignmentHistoryError, setAssignmentHistoryError] = useState('');
  const [deviceAssignmentVehicle, setDeviceAssignmentVehicle] = useState(null);
  const [deviceAssignmentData, setDeviceAssignmentData] = useState(null);
  const [deviceAssignmentLoading, setDeviceAssignmentLoading] = useState(false);
  const [deviceAssignmentSaving, setDeviceAssignmentSaving] = useState(false);
  const [deviceAssignmentError, setDeviceAssignmentError] = useState('');
  const [selectedDeviceId, setSelectedDeviceId] = useState('');
  const [vehicleDetails, setVehicleDetails] = useState(null);
  const [vehicleDetailsLoading, setVehicleDetailsLoading] = useState(false);
  const [vehicleDetailsError, setVehicleDetailsError] = useState('');
  const [form, setForm] = useState({
    plate: '', branch: '', organization: '', owner_user: '',
  });

  const { isSiteAdmin, isPersonal, isMainUser, isBranchManager } = useAuth();

  // Fetch
  const fetchVehicles = useCallback(async () => {
    const params = showArchived ? { include_archived: 'true' } : {};
    return fetchAllPages(vehiclesAPI.list, params);
  }, [showArchived]);

  const fetchBranches = useCallback(() => fetchAllPages(branchesAPI.list), []);

  const fetchOrganizations = useCallback(() => fetchAllPages(organizationsAPI.list), []);

  const fetchVehicleTypes = useCallback(() => fetchAllPages(vehicleTypesAPI.list), []);

  const fetchPersonalUsers = useCallback(() => isSiteAdmin
    ? fetchAllPages(usersAPI.list, { role: 'personal_user', account_type: 'personal' })
    : Promise.resolve([]), [isSiteAdmin]);

  const { data: vehicles, loading, error, refetch } = useApi(fetchVehicles, [fetchVehicles]);
  const {
    data: branches,
    error: branchesError,
    refetch: refetchBranches,
  } = useApi(fetchBranches, []);
  const {
    data: vehicleTypes,
    error: vehicleTypesError,
    refetch: refetchVehicleTypes,
  } = useApi(fetchVehicleTypes, [fetchVehicleTypes]);
  const {
    data: organizations,
    error: organizationsError,
    refetch: refetchOrganizations,
  } = useApi(fetchOrganizations, []);
  const { data: personalUsers, error: personalUsersError } = useApi(fetchPersonalUsers, [fetchPersonalUsers]);

  // فیلتر
  const filtered = useMemo(() => {
    if (!vehicles) return [];
    const normalizedSearch = normalizePlateSearch(search);
    return vehicles.filter((v) => {
      if (normalizedSearch && !normalizePlateSearch(v.plate).includes(normalizedSearch)) return false;
      if (filterBranch && v.branch !== Number(filterBranch)) return false;
      if (filterType && v.vehicle_type !== Number(filterType)) return false;
      if (filterDeviceStatus && v.device_status !== filterDeviceStatus) return false;
      return true;
    });
  }, [vehicles, search, filterBranch, filterType, filterDeviceStatus]);

  // آپشن‌ها
  const selectedOrganizationId = form.organization ? Number(form.organization) : null;
  const branchOptions = useMemo(() => {
    return (branches || [])
      .filter((b) => !isSiteAdmin || !selectedOrganizationId || b.organization === selectedOrganizationId)
      .map((b) => ({
        value: b.id,
        status: b.status,
        label: isSiteAdmin && b.organization_name
          ? `${b.organization_name} — ${b.name}`
          : b.name,
      }));
  }, [branches, isSiteAdmin, selectedOrganizationId]);

  const assignableBranchOptions = useMemo(
    () => branchOptions.filter((branch) => branch.status === 'active'),
    [branchOptions],
  );

  const organizationOptions = useMemo(() => (organizations || [])
    .filter((organization) => organization.status === 'active')
    .map((organization) => ({ value: organization.id, label: organization.name })), [organizations]);

  const personalOwnerOptions = useMemo(() => (personalUsers || [])
    .filter((user) => user.is_active)
    .map((user) => ({ value: user.id, label: user.full_name || user.username })), [personalUsers]);

  const typeOptions = useMemo(() => {
    return (vehicleTypes || []).map((t) => ({ value: t.id, label: t.name }));
  }, [vehicleTypes]);

  // اگه Branch Manager بود، شعبه‌اش رو پیش‌فرض کن
  useEffect(() => {
    if (isBranchManager && branches?.length === 1 && !form.branch) {
      // Apply the branch default after the branch list has loaded.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setForm((f) => ({ ...f, branch: branches[0].id }));
    }
  }, [isBranchManager, branches]); // eslint-disable-line react-hooks/exhaustive-deps

  const canCreate = isSiteAdmin || isMainUser || isPersonal;
  const showBranchColumn = isSiteAdmin || isMainUser || isBranchManager;

  // ذخیره
  const handleSubmit = async (e) => {
    e.preventDefault();
    if (isSiteAdmin && !form.organization && !form.owner_user) {
      alert('برای ثبت خودروی شخصی، انتخاب مالک شخصی الزامی است.');
      return;
    }
    setSaving(true);
    try {
      const payload = {
        plate: form.plate,
        branch: form.branch || null,
      };
      if (isSiteAdmin) {
        payload.organization = form.organization || null;
        payload.owner_user = form.organization ? null : (form.owner_user || null);
      }

      if (editingVehicle) {
        if (String(form.branch || '') !== String(editingVehicle.branch || '')) {
          let activeAssignments;
          try {
            activeAssignments = await fetchAllPages(
              driverVehicleAssignmentsAPI.list,
              { vehicle: editingVehicle.id, active: 'true' },
            );
          } catch {
            alert('بررسی وضعیت تخصیص خودرو ناموفق بود؛ برای جلوگیری از انتقال ناایمن، عملیات انجام نشد.');
            return;
          }
          if (activeAssignments.length > 0) {
            const assignment = activeAssignments[0];
            const approved = confirm(
              `این خودرو هنوز به راننده «${assignment.driver_name || 'نامشخص'}» تخصیص دارد.\n` +
              'با تأیید، تخصیص فعلی با حفظ سابقه پایان می‌یابد و خودرو به شعبه مقصد منتقل می‌شود. ادامه می‌دهید؟',
            );
            if (!approved) return;
            payload.release_active_assignment = true;
          }
        }
        await vehiclesAPI.update(editingVehicle.id, payload);
      } else {
        await vehiclesAPI.create(payload);
      }

      setModalOpen(false);
      setEditingVehicle(null);
      setForm({
        plate: '',
        branch: isBranchManager && branches?.[0]?.id || '',
        organization: '',
        owner_user: '',
      });
      refetch();
    } catch (err) {
      console.error('Error saving vehicle:', err);
      const errMsg = getApiErrorMessages(err).join('\n');
      alert('خطا در ذخیره خودرو:\n' + errMsg);
    } finally {
      setSaving(false);
    }
  };

  const handleEdit = (vehicle) => {
    setEditingVehicle(vehicle);
    setForm({
      plate: vehicle.plate,
      branch: vehicle.branch || '',
      organization: vehicle.organization || '',
      owner_user: vehicle.owner_user || '',
    });
    setModalOpen(true);
  };

  const openVehicleDetails = async (vehicle) => {
    setVehicleDetails(vehicle);
    setVehicleDetailsError('');
    setVehicleDetailsLoading(true);
    try {
      const details = await vehiclesAPI.get(vehicle.id);
      setVehicleDetails((current) => current?.id === vehicle.id ? { ...current, ...details } : current);
    } catch {
      setVehicleDetailsError('دریافت جزئیات کامل خودرو ناموفق بود. اطلاعات فهرست همچنان قابل مشاهده است.');
    } finally {
      setVehicleDetailsLoading(false);
    }
  };

  const openVehicleAssignmentHistory = async (vehicle) => {
    setAssignmentHistoryVehicle(vehicle);
    setVehicleAssignments([]);
    setAssignmentHistoryError('');
    setAssignmentHistoryLoading(true);
    try {
      const result = await fetchAllPages(driverVehicleAssignmentsAPI.list, { vehicle: vehicle.id });
      setVehicleAssignments(result);
    } catch {
      setAssignmentHistoryError('دریافت سوابق رانندگان این خودرو ناموفق بود. لطفاً دوباره تلاش کنید.');
    } finally {
      setAssignmentHistoryLoading(false);
    }
  };

  const openDeviceAssignment = async (vehicle) => {
    setDeviceAssignmentVehicle(vehicle);
    setDeviceAssignmentData(null);
    setSelectedDeviceId('');
    setDeviceAssignmentError('');
    setDeviceAssignmentLoading(true);
    try {
      const result = await vehiclesAPI.deviceAssignment(vehicle.id);
      setDeviceAssignmentData(result);
    } catch (err) {
      setDeviceAssignmentError(getApiErrorMessage(err));
    } finally {
      setDeviceAssignmentLoading(false);
    }
  };

  const submitDeviceAssignment = async () => {
    if (!deviceAssignmentVehicle || !selectedDeviceId || !deviceAssignmentData) return;
    const currentDevice = deviceAssignmentData.current_device;
    const selectedDevice = deviceAssignmentData.available_devices.find(
      (device) => String(device.id) === String(selectedDeviceId),
    );
    if (!selectedDevice) {
      setDeviceAssignmentError('دستگاه انتخاب‌شده دیگر در فهرست دستگاه‌های مجاز نیست؛ فهرست را تازه‌سازی کنید.');
      return;
    }
    const payload = { device_id: Number(selectedDeviceId) };
    if (currentDevice) {
      const approved = confirm(
        `دستگاه با شماره IMEI ${currentDevice.imei} روی این خودرو نصب است.\nآیا دستگاه جدید با IMEI ${selectedDevice.imei} جایگزین شود؟\nوضعیت، مشتری و شعبه دستگاه قبلی بدون تغییر باقی می‌ماند و دریافت اطلاعات GPS آن ادامه خواهد داشت.`,
      );
      if (!approved) return;
      payload.replace_device_id = currentDevice.id;
    }
    setDeviceAssignmentSaving(true);
    setDeviceAssignmentError('');
    try {
      await vehiclesAPI.assignDevice(deviceAssignmentVehicle.id, payload);
      setDeviceAssignmentVehicle(null);
      setDeviceAssignmentData(null);
      setSelectedDeviceId('');
      refetch();
    } catch (err) {
      setDeviceAssignmentError(getApiErrorMessage(err));
    } finally {
      setDeviceAssignmentSaving(false);
    }
  };

  const handleArchive = async (vehicle) => {
    const confirmation = prompt(`برای بایگانی خودرو، پلاک آن را دقیقاً وارد کنید:\n${vehicle.plate}`);
    if (confirmation === null) return;
    try {
      await vehiclesAPI.archive(vehicle.id, confirmation.trim());
      refetch();
    } catch (err) {
      alert(getApiErrorMessage(err));
    }
  };

  const handleRestore = async (id) => {
    if (!confirm('خودرو از بایگانی خارج شود؟')) return;
    try {
      await vehiclesAPI.restore(id);
      refetch();
    } catch (err) {
      alert(getApiErrorMessage(err));
    }
  };

  const getMenuItems = (vehicle) => {
    const items = [];

    if (isSiteAdmin || isMainUser) {
      items.push({
        label: 'سوابق رانندگان',
        icon: Eye,
        onClick: () => openVehicleAssignmentHistory(vehicle),
      });
    }

    if (vehicle.is_archived) {
      if (isSiteAdmin) items.push({ label: 'بازیابی از بایگانی', icon: RotateCcw, onClick: () => handleRestore(vehicle.id) });
      return items;
    }

    if (isSiteAdmin || isMainUser || isPersonal) {
      items.push({
        label: 'اختصاص دستگاه',
        icon: Link2,
        onClick: () => openDeviceAssignment(vehicle),
      });
    }

    if (isSiteAdmin || isMainUser || isPersonal) {
      items.push({
        label: 'ویرایش',
        icon: Pencil,
        onClick: () => handleEdit(vehicle),
      });
    }

    if (isSiteAdmin || isMainUser || isPersonal) {
      items.push({
        label: 'بایگانی',
        icon: Archive,
        variant: 'danger',
        onClick: () => handleArchive(vehicle),
      });
    }

    if (isPersonal) {
      items.push({
        label: 'مشاهده جزئیات',
        icon: Eye,
        onClick: () => openVehicleDetails(vehicle),
      });
    }

    return items;
  };

  if (loading) {
    return (
      <div className="space-y-6">
        <PageHeader title="خودروها" subtitle="در حال بارگذاری..." />
        <Card><LoadingSpinner /></Card>
      </div>
    );
  }

  if (error) {
    return (
      <div className="space-y-6">
        <PageHeader title="خودروها" subtitle="خطا در دریافت اطلاعات" />
        <Card><ErrorState error={error} onRetry={refetch} /></Card>
      </div>
    );
  }

  return (
    <div className="space-y-6">

      <PageHeader
        title={isPersonal ? 'خودروهای من' : 'خودروها'}
        subtitle={
          isPersonal
            ? `مشاهده خودروهای شخصی — ${filtered.length} خودرو`
            : `مدیریت خودروهای ناوگان — ${filtered.length} خودرو`
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {canCreate && (
              <Button icon={Plus} onClick={() => {
                setEditingVehicle(null);
                setForm({
                  plate: '',
                  branch: isBranchManager && branches?.[0]?.id || '',
                  organization: '',
                  owner_user: '',
                });
                setModalOpen(true);
              }}>
                افزودن خودرو
              </Button>
            )}
          </div>
        }
      />

      {(branchesError || vehicleTypesError || organizationsError) && (
        <div className="space-y-2">
          {branchesError && <ErrorState error={branchesError} onRetry={refetchBranches} compact />}
          {vehicleTypesError && <ErrorState error={vehicleTypesError} onRetry={refetchVehicleTypes} compact />}
          {organizationsError && <ErrorState error={organizationsError} onRetry={refetchOrganizations} compact />}
        </div>
      )}

      {isPersonal && (
        <Card>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <div className="rounded-xl bg-bg-base p-4">
              <div className="text-xs text-text-muted">کل خودروهای من</div>
              <div className="mt-2 text-2xl font-bold tabular-nums text-text-primary">{(vehicles || []).length.toLocaleString('fa-IR')}</div>
            </div>
            <div className="rounded-xl bg-bg-base p-4">
              <div className="text-xs text-text-muted">دارای سرویس فعال</div>
              <div className="mt-2 text-2xl font-bold tabular-nums text-success">{(vehicles || []).filter((vehicle) => vehicle.device_status === 'active').length.toLocaleString('fa-IR')}</div>
            </div>
            <div className="rounded-xl bg-bg-base p-4">
              <div className="text-xs text-text-muted">سرویس غیرفعال</div>
              <div className="mt-2 text-2xl font-bold tabular-nums text-text-secondary">{(vehicles || []).filter((vehicle) => vehicle.device_status === 'offline').length.toLocaleString('fa-IR')}</div>
            </div>
            <div className="rounded-xl bg-bg-base p-4">
              <div className="text-xs text-text-muted">بدون دستگاه قابل مشاهده</div>
              <div className="mt-2 text-2xl font-bold tabular-nums text-text-muted">{(vehicles || []).filter((vehicle) => vehicle.device_status === 'none').length.toLocaleString('fa-IR')}</div>
            </div>
          </div>
          <p className="mt-3 text-[11px] leading-5 text-text-muted">
            این آمار از فهرست خودروهای متعلق به حساب شما و دستگاه‌های مجاز قابل مشاهده محاسبه می‌شود.
          </p>
        </Card>
      )}

      {isSiteAdmin && (
        <Card>
          <label className="flex items-center gap-2 text-sm text-text-secondary">
            <input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />
            نمایش خودروهای بایگانی‌شده
          </label>
        </Card>
      )}

      <Card>
        <div className={`grid grid-cols-1 gap-4 ${
          showBranchColumn ? 'md:grid-cols-2 xl:grid-cols-4' : 'md:grid-cols-2 xl:grid-cols-3'
        }`}>
          <Input
            icon={Search}
            placeholder="جستجوی پلاک..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          {showBranchColumn && (
            <Select
              placeholder="همه شعبه‌ها"
              value={filterBranch}
              onChange={(e) => setFilterBranch(e.target.value)}
              options={branchOptions}
            />
          )}
          <Select
            placeholder="همه انواع"
            value={filterType}
            onChange={(e) => setFilterType(e.target.value)}
            options={typeOptions}
          />
          <Select
            placeholder="همه وضعیت‌های دستگاه"
            value={filterDeviceStatus}
            onChange={(e) => setFilterDeviceStatus(e.target.value)}
            options={[
              { value: 'active', label: 'دارای دستگاه فعال' },
              { value: 'none', label: 'بدون دستگاه قابل مشاهده' },
              { value: 'offline', label: 'دارای دستگاه با سرویس غیرفعال' },
            ]}
          />
        </div>
      </Card>

      <Card>
        {filtered.length === 0 ? (
          <EmptyState
            icon={Truck}
            {...getListEmptyState({
              entity: 'خودرویی',
              hasRecords: Boolean(vehicles?.length),
              hasFilters: Boolean(search.trim() || filterBranch || filterType || filterDeviceStatus),
              archived: showArchived,
            })}
            action={(search.trim() || filterBranch || filterType || filterDeviceStatus) ? (
              <Button variant="secondary" size="sm" onClick={() => {
                setSearch('');
                setFilterBranch('');
                setFilterType('');
                setSearchParams((current) => {
                  const next = new URLSearchParams(current);
                  next.delete('branch');
                  return next;
                });
                setFilterDeviceStatus('');
              }}>
                پاک کردن جستجو و فیلترها
              </Button>
            ) : null}
          />
        ) : (
          <>
          <div className="grid grid-cols-1 gap-3 lg:hidden">
            {filtered.map((v) => {
              const devStatus = deviceStatusMap[v.device_status] || deviceStatusMap.none;
              return (
                <article key={v.id} className="rounded-card border border-border-base bg-bg-base p-3">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div data-latin-digits="true" className="font-mono text-base font-semibold text-text-primary">{v.plate}</div>
                      {v.is_archived && <Badge variant="warning">بایگانی‌شده</Badge>}
                    </div>
                    {getMenuItems(v).length > 0 && <ActionMenu items={getMenuItems(v)} />}
                  </div>
                  <div className="mt-3 grid grid-cols-2 gap-x-3 gap-y-2 border-t border-border-base pt-3 text-xs">
                    {(isSiteAdmin || isMainUser || isBranchManager) && <div><div className="text-text-muted">مالک خودرو</div><div className="mt-1 text-text-primary">{v.organization_name || v.owner_name || '—'}</div></div>}
                    {(showBranchColumn || isBranchManager) && <div><div className="text-text-muted">شعبه</div><div className="mt-1 text-text-primary">{v.branch_name || '—'}</div></div>}
                    <div><div className="text-text-muted">وضعیت دستگاه</div><div className="mt-1"><Badge variant={devStatus.variant}>{devStatus.label}</Badge></div></div>
                  </div>
                </article>
              );
            })}
          </div>
          <div className="hidden w-full min-w-0 overflow-x-auto lg:block">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border-base">
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">پلاک</th>
                  {(isSiteAdmin || isMainUser || isBranchManager) && <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">مالک خودرو</th>}
                  {showBranchColumn && (
                    <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">شعبه</th>
                  )}
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">دستگاه</th>
                  <th className="w-12"></th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((v) => {
                  const devStatus = deviceStatusMap[v.device_status] || deviceStatusMap.none;
                  return (
                    <tr
                      key={v.id}
                      className="border-b border-border-base last:border-0 hover:bg-bg-hover transition-colors"
                    >
                      <td className="py-3 px-4">
                        <span data-latin-digits="true" className="font-mono font-medium text-text-primary">{v.plate}</span>
                        {v.is_archived && <Badge variant="warning">بایگانی‌شده</Badge>}
                      </td>
                      {(isSiteAdmin || isMainUser || isBranchManager) && <td className="py-3 px-4 text-text-secondary">{v.organization_name || v.owner_name || '—'}</td>}
                      {showBranchColumn && (
                        <td className="py-3 px-4 text-text-secondary">{v.branch_name || '—'}</td>
                      )}
                      <td className="py-3 px-4">
                        <Badge variant={devStatus.variant}>{devStatus.label}</Badge>
                      </td>
                      <td className="py-3 px-2">
                        <ActionMenu items={getMenuItems(v)} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          </>
        )}
      </Card>

      <Modal
        open={Boolean(deviceAssignmentVehicle)}
        onClose={() => {
          if (deviceAssignmentSaving) return;
          setDeviceAssignmentVehicle(null);
          setDeviceAssignmentData(null);
          setDeviceAssignmentError('');
          setSelectedDeviceId('');
        }}
        title={deviceAssignmentVehicle ? <span data-latin-digits="true">اختصاص دستگاه — {deviceAssignmentVehicle.plate}</span> : 'اختصاص دستگاه'}
        footer={
          <div className="flex items-center justify-end gap-2">
            <Button
              variant="secondary"
              onClick={() => {
                setDeviceAssignmentVehicle(null);
                setDeviceAssignmentData(null);
                setDeviceAssignmentError('');
                setSelectedDeviceId('');
              }}
              disabled={deviceAssignmentSaving}
            >
              انصراف
            </Button>
            <Button
              onClick={submitDeviceAssignment}
              disabled={deviceAssignmentSaving || deviceAssignmentLoading || !selectedDeviceId}
            >
              {deviceAssignmentSaving ? 'در حال ذخیره...' : 'اختصاص دستگاه'}
            </Button>
          </div>
        }
      >
        <div className="space-y-4">
          {deviceAssignmentLoading && (
            <div className="py-4 text-center text-sm text-text-muted">در حال دریافت دستگاه‌های مجاز مشتری...</div>
          )}
          {deviceAssignmentError && (
            <div className="space-y-3 rounded-lg border border-warning/25 bg-warning/5 p-3 text-sm text-text-secondary">
              <div>{deviceAssignmentError}</div>
              <Button variant="secondary" size="sm" onClick={() => openDeviceAssignment(deviceAssignmentVehicle)}>
                تلاش دوباره
              </Button>
            </div>
          )}
          {!deviceAssignmentLoading && deviceAssignmentData && (
            <>
              {deviceAssignmentData.current_device ? (
                <div className="rounded-xl border border-border-base bg-bg-base p-3">
                  <div className="text-xs text-text-muted">دستگاه فعلی خودرو</div>
                  <div data-latin-digits="true" dir="ltr" className="mt-1 font-mono font-semibold text-text-primary">
                    {deviceAssignmentData.current_device.imei}
                  </div>
                  <div className="mt-1 text-xs text-text-secondary">
                    وضعیت: {deviceAssignmentData.current_device.management_status}
                    {deviceAssignmentVehicle?.organization && deviceAssignmentData.current_device.branch__name ? ` — شعبه: ${deviceAssignmentData.current_device.branch__name}` : ''}
                  </div>
                </div>
              ) : (
                <div className="rounded-xl border border-border-base bg-bg-base p-3 text-sm text-text-secondary">
                  در حال حاضر دستگاهی به این خودرو متصل نیست.
                </div>
              )}
              {deviceAssignmentData.available_devices.length > 0 ? (
                <Select
                  label="انتخاب دستگاه آزاد متعلق به همین مشتری"
                  placeholder="انتخاب دستگاه بر اساس IMEI..."
                  value={selectedDeviceId}
                  onChange={(event) => setSelectedDeviceId(event.target.value)}
                  options={deviceAssignmentData.available_devices.map((device) => ({
                    value: device.id,
                    label: `${device.imei}${deviceAssignmentVehicle?.organization ? (device.branch__name ? ` — ${device.branch__name}` : ' — بدون شعبه') : ''}`,
                  }))}
                />
              ) : (
                <div className="py-3 text-center text-sm text-text-muted">
                  دستگاه آزاد و واجد شرایطی برای این مشتری پیدا نشد.
                </div>
              )}
              {deviceAssignmentData.current_device && (
                <p className="text-xs leading-6 text-text-muted">
                  با تأیید جایگزینی، دستگاه قبلی از خودرو جدا می‌شود؛ وضعیت عملیاتی، مالکیت، مشتری، شعبه و دریافت GPS آن تغییر نمی‌کند.
                </p>
              )}
            </>
          )}
        </div>
      </Modal>

      <Modal
        open={Boolean(assignmentHistoryVehicle)}
        onClose={() => {
          setAssignmentHistoryVehicle(null);
          setVehicleAssignments([]);
          setAssignmentHistoryError('');
        }}
        title={assignmentHistoryVehicle ? <span data-latin-digits="true">سوابق رانندگان خودرو — {assignmentHistoryVehicle.plate}</span> : 'سوابق رانندگان خودرو'}
      >
        <div className="space-y-4">
          {assignmentHistoryLoading && (
            <div className="py-4 text-center text-sm text-text-muted">در حال دریافت سوابق رانندگان...</div>
          )}
          {assignmentHistoryError && (
            <div className="space-y-3 rounded-lg border border-border-base p-3 text-sm text-text-secondary">
              <div>{assignmentHistoryError}</div>
              <Button variant="secondary" size="sm" onClick={() => openVehicleAssignmentHistory(assignmentHistoryVehicle)}>
                تلاش دوباره
              </Button>
            </div>
          )}
          {!assignmentHistoryLoading && !assignmentHistoryError && vehicleAssignments.length === 0 && (
            <div className="py-4 text-center text-sm text-text-muted">برای این خودرو سابقهٔ تخصیص راننده ثبت نشده است.</div>
          )}
          {!assignmentHistoryLoading && !assignmentHistoryError && vehicleAssignments.length > 0 && (
            <div className="space-y-3">
              <h4 className="text-xs font-medium text-text-muted">تاریخچه تخصیص‌ها</h4>
              {vehicleAssignments.map((assignment) => (
                <div key={assignment.id} className="rounded-lg border border-border-base p-3">
                  <div className="font-medium text-text-primary">{assignment.driver_name || 'راننده نامشخص'}</div>
                  <div className="mt-2 grid grid-cols-2 gap-3 text-xs">
                    <div>
                      <div className="text-text-muted">شروع تخصیص</div>
                      <div className="mt-1 text-text-secondary">{formatJalaliDateTime(assignment.started_at)}</div>
                    </div>
                    <div>
                      <div className="text-text-muted">پایان تخصیص</div>
                      <div className="mt-1 text-text-secondary">
                        {assignment.ended_at ? formatJalaliDateTime(assignment.ended_at) : 'فعال'}
                      </div>
                    </div>
                    <div>
                      <div className="text-text-muted">شعبه در زمان تخصیص</div>
                      <div className="mt-1 text-text-secondary">{assignment.branch_name || '—'}</div>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </Modal>

      {/* مودال */}
      {canCreate && (
        <Modal
          open={modalOpen}
          onClose={() => {
            setModalOpen(false);
            setEditingVehicle(null);
          }}
          title={editingVehicle ? 'ویرایش خودرو' : 'افزودن خودرو'}
          footer={
            <>
              <Button variant="secondary" onClick={() => {
                setModalOpen(false);
                setEditingVehicle(null);
              }} disabled={saving}>
                انصراف
              </Button>
              <Button type="submit" form="add-vehicle-form" disabled={saving}>
                {saving ? 'در حال ذخیره...' : 'ذخیره'}
              </Button>
            </>
          }
        >
          <Form id="add-vehicle-form" onSubmit={handleSubmit} className="space-y-4">
            {organizationsError && <ErrorState error={organizationsError} onRetry={refetchOrganizations} compact />}
            {branchesError && <ErrorState error={branchesError} onRetry={refetchBranches} compact />}
            <Input
              label="پلاک خودرو"
              placeholder="مثلاً ۱۲ب۳۴۵۶۷"
              value={form.plate}
              onChange={(e) => setForm({ ...form, plate: e.target.value })}
              required
            />
            {isSiteAdmin && !editingVehicle && (
              <>
                <Select
                  label="شرکت مالک"
                  placeholder="برای خودروی شرکتی انتخاب کنید..."
                  value={form.organization}
                  onChange={(e) => setForm({ ...form, organization: e.target.value, owner_user: '', branch: '' })}
                  options={organizationOptions}
                />
                {!form.organization && (
                  <Select
                    label="مالک شخصی"
                    placeholder="برای خودروی شخصی، مشتری را انتخاب کنید..."
                    value={form.owner_user}
                    onChange={(e) => setForm({ ...form, owner_user: e.target.value, branch: '' })}
                    options={personalOwnerOptions}
                  />
                )}
                {personalUsersError && <ErrorState error={personalUsersError} compact />}
              </>
            )}
            {isSiteAdmin && editingVehicle && !editingVehicle.organization && (
              <>
              {personalUsersError && <ErrorState error={personalUsersError} compact />}
              <Select
                label="مالک شخصی"
                placeholder="انتخاب مشتری..."
                value={form.owner_user}
                onChange={(e) => setForm({ ...form, owner_user: e.target.value })}
                options={personalOwnerOptions}
              />
              </>
            )}
            {(isMainUser || (isSiteAdmin && Boolean(form.organization))) && (
              <Select
                label="شعبه (اختیاری)"
                placeholder="انتخاب کنید..."
                value={form.branch}
                onChange={(e) => setForm({ ...form, branch: e.target.value })}
                options={assignableBranchOptions}
              />
            )}
          </Form>
        </Modal>
      )}

      {isPersonal && (
        <Modal
          open={Boolean(vehicleDetails)}
          onClose={() => {
            setVehicleDetails(null);
            setVehicleDetailsLoading(false);
            setVehicleDetailsError('');
          }}
          title={vehicleDetails ? <span data-latin-digits="true">جزئیات خودرو — {vehicleDetails.plate}</span> : 'جزئیات خودرو'}
        >
          <div className="space-y-4">
            {vehicleDetailsLoading && (
              <div className="py-3 text-center text-sm text-text-muted">در حال دریافت جزئیات خودرو...</div>
            )}
            {vehicleDetailsError && (
              <div className="rounded-xl border border-warning/25 bg-warning/5 p-3 text-sm leading-6 text-text-secondary">
                {vehicleDetailsError}
                <div className="mt-3">
                  <Button variant="secondary" size="sm" onClick={() => openVehicleDetails(vehicleDetails)}>
                    تلاش دوباره
                  </Button>
                </div>
              </div>
            )}
            {vehicleDetails && (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="rounded-xl bg-bg-base p-3">
                  <div className="text-xs text-text-muted">پلاک</div>
                  <div data-latin-digits="true" className="mt-1 font-mono font-semibold text-text-primary">{vehicleDetails.plate}</div>
                </div>
                <div className="rounded-xl bg-bg-base p-3">
                  <div className="text-xs text-text-muted">نوع خودرو</div>
                  <div className="mt-1 text-sm font-semibold text-text-primary">{vehicleDetails.vehicle_type_name || 'ثبت نشده'}</div>
                </div>
                <div className="rounded-xl bg-bg-base p-3">
                  <div className="text-xs text-text-muted">دستگاه مجاز متصل</div>
                  <div data-latin-digits="true" className="mt-1 font-mono text-sm text-text-primary" dir="ltr">{vehicleDetails.device_imei || 'دستگاه قابل مشاهده‌ای متصل نیست'}</div>
                </div>
                <div className="rounded-xl bg-bg-base p-3">
                  <div className="text-xs text-text-muted">وضعیت سرویس</div>
                  <div className="mt-1 text-sm text-text-primary">{deviceStatusMap[vehicleDetails.device_status]?.label || (vehicleDetails.device_imei ? 'دستگاه متصل' : 'بدون دستگاه')}</div>
                </div>
                <div className="rounded-xl bg-bg-base p-3">
                  <div className="text-xs text-text-muted">تاریخ ثبت</div>
                  <div className="mt-1 text-sm text-text-primary">{vehicleDetails.created_at ? formatJalaliDateTime(vehicleDetails.created_at) : '—'}</div>
                </div>
                <div className="rounded-xl bg-bg-base p-3">
                  <div className="text-xs text-text-muted">آخرین ویرایش</div>
                  <div className="mt-1 text-sm text-text-primary">{vehicleDetails.updated_at ? formatJalaliDateTime(vehicleDetails.updated_at) : '—'}</div>
                </div>
              </div>
            )}
          </div>
        </Modal>
      )}

    </div>
  );
}
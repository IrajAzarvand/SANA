import Form from '../components/Form.jsx';
import { useState, useMemo, useCallback, useEffect } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Search, Plus, Users, Pencil, Archive, RotateCcw, Phone, CreditCard, Eye, Car, X } from 'lucide-react';
import PageHeader from '../components/PageHeader';
import Card from '../components/Card';
import Button from '../components/Button';
import Input from '../components/Input';
import Select from '../components/Select';
import Modal from '../components/Modal';
import EmptyState from '../components/EmptyState';
import ActionMenu from '../components/ActionMenu';
import LoadingSpinner from '../components/LoadingSpinner';
import ErrorState from '../components/ErrorState';
import { getListEmptyState } from '../utils/listEmptyState';
import JalaliDatePicker from '../components/JalaliDatePicker';
import { useAuth } from '../context/AuthContext';
import { driversAPI, vehiclesAPI, driverVehicleAssignmentsAPI } from '../api/services/fleet';
import { branchesAPI, organizationsAPI } from '../api/services/organizations';
import { fetchAllPages } from '../utils/fetchAllPages';
import { useApi } from '../hooks/useApi';
import { getApiErrorMessage, getApiErrorMessages } from '../utils/apiErrorMessage.js';
import { formatJalaliDateTime, tehranDateTimeToISOString, toJalali } from '../utils/dateUtils';

const positions = [
  { value: 'driver',     label: 'راننده' },
  { value: 'senior',     label: 'راننده ارشد' },
  { value: 'supervisor', label: 'سرپرست رانندگان' },
];

const licenseTypes = [
  { value: 'base1', label: 'پایه یکم' },
  { value: 'base2', label: 'پایه دوم' },
  { value: 'base3', label: 'پایه سوم' },
  { value: 'special', label: 'ویژه' },
  { value: 'motorcycle', label: 'موتور سیکلت' },
];

const licenseTypeLabels = Object.fromEntries(licenseTypes.map(({ value, label }) => [value, label]));

export default function Drivers() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [search, setSearch] = useState('');
  const [filterBranch, setFilterBranch] = useState(() => searchParams.get('branch') || '');
  const [filterPosition, setFilterPosition] = useState('');
  const [showArchived, setShowArchived] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [editingDriver, setEditingDriver] = useState(null);
  const [saving, setSaving] = useState(false);
  const [assignmentModalOpen, setAssignmentModalOpen] = useState(false);
  const [assignmentDriver, setAssignmentDriver] = useState(null);
  const [assignmentVehicle, setAssignmentVehicle] = useState('');
  const [assignmentStartDate, setAssignmentStartDate] = useState('');
  const [assignmentStartTime, setAssignmentStartTime] = useState('');
  const [assignmentSaving, setAssignmentSaving] = useState(false);
  const [driverAssignments, setDriverAssignments] = useState([]);
  const [assignmentsLoading, setAssignmentsLoading] = useState(false);
  const [assignmentsError, setAssignmentsError] = useState('');


  const [form, setForm] = useState({
    first_name: '', last_name: '', national_id: '', mobile: '',
    personnel_code: '', position: 'driver',
    license_number: '', license_type: '', license_expiry: '',
    branch: '', organization: '',
  });

  const { isSiteAdmin, isBranchManager, isMainUser } = useAuth();

  const fetchDrivers = useCallback(async () => {
    return fetchAllPages(driversAPI.list, showArchived && isSiteAdmin ? { include_archived: 'true' } : {});
  }, [showArchived, isSiteAdmin]);

  const fetchBranches = useCallback(() => fetchAllPages(branchesAPI.list), []);

  const fetchOrganizations = useCallback(() => (
    isSiteAdmin ? fetchAllPages(organizationsAPI.list) : Promise.resolve([])
  ), [isSiteAdmin]);

  const { data: drivers, loading, error, refetch } = useApi(fetchDrivers, [fetchDrivers]);
  const {
    data: branches,
    error: branchesError,
    refetch: refetchBranches,
  } = useApi(fetchBranches, []);
  const {
    data: organizations,
    error: organizationsError,
    refetch: refetchOrganizations,
  } = useApi(fetchOrganizations, [fetchOrganizations]);
  const fetchVehicles = useCallback(async () => {
    return fetchAllPages(vehiclesAPI.list);
  }, []);

  const {
    data: vehicles,
    loading: vehiclesLoading,
    error: vehiclesError,
    refetch: refetchVehicles,
  } = useApi(fetchVehicles, []);


  const filtered = useMemo(() => {
    if (!drivers) return [];
    return drivers.filter((d) => {
      const fullName = `${d.first_name} ${d.last_name}`;
      if (search && !fullName.includes(search) &&
          !(d.mobile && d.mobile.includes(search)) &&
          !(d.personnel_code && d.personnel_code.includes(search))) return false;
      if (filterBranch && d.branch !== Number(filterBranch)) return false;
      if (filterPosition && d.position !== filterPosition) return false;
      return true;
    });
  }, [drivers, search, filterBranch, filterPosition]);

  const organizationOptions = useMemo(() => (
    (organizations || [])
      .filter((organization) => organization.status === 'active')
      .map((organization) => ({ value: organization.id, label: organization.name }))
  ), [organizations]);

  const branchFilterOptions = useMemo(() => (
    (branches || []).map((branch) => ({
      value: branch.id,
      label: isSiteAdmin && branch.organization_name
        ? `${branch.organization_name} — ${branch.name}`
        : branch.name,
    }))
  ), [branches, isSiteAdmin]);

  const branchOptions = useMemo(() => {
    return (branches || [])
      .filter((branch) => (
        (!isSiteAdmin || (form.organization && branch.organization === Number(form.organization))) &&
        (branch.status === 'active' || branch.id === Number(form.branch))
      ))
      .map((branch) => ({ value: branch.id, label: branch.name }));
  }, [branches, form.organization, form.branch, isSiteAdmin]);

  // اگه Branch Manager بود، شعبه‌اش رو پیش‌فرض کن
  useEffect(() => {
    if (isBranchManager && branches?.length === 1 && !form.branch) {
      // Apply the branch default after the branch list has loaded.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setForm((f) => ({ ...f, branch: branches[0].id }));
    }
  }, [isBranchManager, branches]); // eslint-disable-line react-hooks/exhaustive-deps

  const canEdit = isSiteAdmin || isMainUser;
  const showBranchColumn = isSiteAdmin || isMainUser;

  const handleSubmit = async (e) => {
    e.preventDefault();
    setSaving(true);
    try {
      const payload = {
        first_name: form.first_name,
        last_name: form.last_name,
        national_id: form.national_id,
        mobile: form.mobile,
        personnel_code: form.personnel_code,
        position: form.position,
        license_number: form.license_number,
        license_type: form.license_type,
        license_expiry: form.license_expiry || null,
        branch: form.branch || null,
      };
      if (!editingDriver && isSiteAdmin) payload.organization = Number(form.organization);

      if (editingDriver) {
        if (String(form.branch || '') !== String(editingDriver.branch || '')) {
          let activeAssignments;
          try {
            activeAssignments = await fetchAllPages(
              driverVehicleAssignmentsAPI.list,
              { driver: editingDriver.id, active: 'true' },
            );
          } catch {
            alert('بررسی وضعیت تخصیص راننده ناموفق بود؛ برای جلوگیری از انتقال ناایمن، عملیات انجام نشد.');
            return;
          }
          if (activeAssignments.length > 0) {
            const assignment = activeAssignments[0];
            const approved = confirm(
              `این راننده هنوز به خودروی «${assignment.vehicle_plate || 'نامشخص'}» تخصیص دارد.\n` +
              'با تأیید، تخصیص فعلی با حفظ سابقه پایان می‌یابد و راننده به شعبه مقصد منتقل می‌شود. ادامه می‌دهید؟',
            );
            if (!approved) return;
            payload.release_active_assignment = true;
          }
        }
        await driversAPI.update(editingDriver.id, payload);
      } else {
        await driversAPI.create(payload);
      }

      setModalOpen(false);
      setEditingDriver(null);
      resetForm();
      refetch();
    } catch (err) {
      console.error('Error saving driver:', err);
      const errMsg = getApiErrorMessages(err).join('\n');
      alert('خطا در ذخیره راننده:\n' + errMsg);
    } finally {
      setSaving(false);
    }
  };

  const resetForm = () => {
    setForm({
      first_name: '', last_name: '', national_id: '', mobile: '',
      personnel_code: '', position: 'driver',
      license_number: '', license_type: '', license_expiry: '',
      branch: isBranchManager && branches?.[0]?.id || '', organization: '',
    });
  };

  const handleEdit = (driver) => {
    setEditingDriver(driver);
    setForm({
      first_name: driver.first_name,
      last_name: driver.last_name,
      national_id: driver.national_id || '',
      mobile: driver.mobile,
      personnel_code: driver.personnel_code || '',
      position: driver.position,
      license_number: driver.license_number || '',
      license_type: driver.license_type || '',
      license_expiry: driver.license_expiry || '',
      branch: driver.branch || '', organization: driver.organization || '',
    });
    setModalOpen(true);
  };

  const loadDriverAssignments = async (driverId) => {
    const result = await fetchAllPages(driverVehicleAssignmentsAPI.list, { driver: driverId });
    setDriverAssignments(result);
  };

  const openDriverAssignmentHistory = async (driver) => {
    setAssignmentDriver(driver);
    setAssignmentVehicle('');
    setAssignmentStartDate('');
    setAssignmentStartTime('');
    setDriverAssignments([]);
    setAssignmentsError('');
    setAssignmentsLoading(true);
    setAssignmentModalOpen(true);
    try {
      await loadDriverAssignments(driver.id);
    } catch {
      setAssignmentsError('دریافت سوابق تخصیص راننده ناموفق بود. لطفاً دوباره تلاش کنید.');
    } finally {
      setAssignmentsLoading(false);
    }
  };

  const handleOpenAssignment = (driver) => openDriverAssignmentHistory(driver);
  const handleViewDriverAssignments = (driver) => openDriverAssignmentHistory(driver);

  const handleCreateAssignment = async (e) => {
    e.preventDefault();
    if (!assignmentDriver || !assignmentVehicle || !assignmentStartDate || !assignmentStartTime) return;

    setAssignmentSaving(true);
    try {
      await driverVehicleAssignmentsAPI.create({
        driver: assignmentDriver.id,
        vehicle: Number(assignmentVehicle),
        started_at: tehranDateTimeToISOString(`${assignmentStartDate}T${assignmentStartTime}`),
      });
      await loadDriverAssignments(assignmentDriver.id);
      setAssignmentVehicle('');
      setAssignmentStartDate('');
      setAssignmentStartTime('');
      alert('تخصیص راننده با موفقیت ثبت شد.');
    } catch (err) {
      const errMsg = getApiErrorMessages(err).join('\n');
      alert('خطا در ثبت تخصیص:\n' + errMsg);
    } finally {
      setAssignmentSaving(false);
    }
  };

  const handleEndAssignment = async (assignment) => {
    if (!confirm('تخصیص فعلی این راننده پایان داده شود؟')) return;
    try {
      await driverVehicleAssignmentsAPI.update(assignment.id, {
        ended_at: new Date().toISOString(),
      });
      await loadDriverAssignments(assignmentDriver.id);
    } catch (err) {
      const errMsg = getApiErrorMessages(err).join('\n');
      alert('خطا در پایان تخصیص:\n' + errMsg);
    }
  };

  const handleArchive = async (driver) => {
    const fullName = `${driver.first_name} ${driver.last_name}`.trim();
    const confirmation = prompt(`برای بایگانی راننده، نام کامل «${fullName}» را دقیقاً وارد کنید:`);
    if (confirmation === null) return;
    try {
      await driversAPI.archive(driver.id, confirmation);
      refetch();
    } catch (err) {
      alert(getApiErrorMessage(err));
    }
  };

  const handleRestore = async (driver) => {
    if (!confirm(`راننده «${driver.first_name} ${driver.last_name}» از بایگانی خارج شود؟`)) return;
    try {
      await driversAPI.restore(driver.id);
      refetch();
    } catch (err) {
      alert(getApiErrorMessage(err));
    }
  };

  const getMenuItems = (driver) => {
    const items = [];

    if (driver.is_archived) {
      if (isSiteAdmin) {
        items.push({
          label: 'بازگردانی',
          icon: RotateCcw,
          onClick: () => handleRestore(driver),
        });
      }
    } else if (canEdit) {
      items.push({
        label: 'ویرایش',
        icon: Pencil,
        onClick: () => handleEdit(driver),
      });
      items.push({
        label: 'تخصیص به خودرو',
        icon: Car,
        onClick: () => handleOpenAssignment(driver),
      });
      items.push({
        label: 'بایگانی',
        icon: Archive,
        variant: 'danger',
        onClick: () => handleArchive(driver),
      });
    } else {
      items.push({
        label: 'مشاهده',
        icon: Eye,
        onClick: () => handleViewDriverAssignments(driver),
      });
    }

    return items;
  };

  if (loading) {
    return (
      <div className="space-y-6">
        <PageHeader title="رانندگان" subtitle="در حال بارگذاری..." />
        <Card><LoadingSpinner /></Card>
      </div>
    );
  }

  if (error) {
    return (
      <div className="space-y-6">
        <PageHeader title="رانندگان" subtitle="خطا در دریافت اطلاعات" />
        <Card><ErrorState error={error} onRetry={refetch} /></Card>
      </div>
    );
  }

  return (
    <div className="space-y-6">

      <PageHeader
        title="رانندگان"
        subtitle={`${filtered.length} راننده ثبت شده`}
        actions={
          canEdit ? (
            <Button icon={Plus} onClick={() => {
              setEditingDriver(null);
              resetForm();
              setModalOpen(true);
            }}>
              افزودن راننده
            </Button>
          ) : null
        }
      />

      {(branchesError || organizationsError) && (
        <div className="space-y-2">
          {branchesError && <ErrorState error={branchesError} onRetry={refetchBranches} compact />}
          {organizationsError && <ErrorState error={organizationsError} onRetry={refetchOrganizations} compact />}
        </div>
      )}

      <Card>
        <div className={`grid grid-cols-1 gap-4 ${
          showBranchColumn ? 'md:grid-cols-3' : 'md:grid-cols-2'
        }`}>
          <Input
            icon={Search}
            placeholder="جستجوی نام، موبایل یا کد پرسنلی..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          {showBranchColumn && (
            <Select
              placeholder="همه شعبه‌ها"
              value={filterBranch}
              onChange={(e) => setFilterBranch(e.target.value)}
              options={branchFilterOptions}
            />
          )}
          <Select
            placeholder="همه سمت‌ها"
            value={filterPosition}
            onChange={(e) => setFilterPosition(e.target.value)}
            options={positions}
          />
          {isSiteAdmin && (
            <label className="flex items-center gap-2 text-sm text-text-secondary">
              <input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />
              نمایش رانندگان بایگانی‌شده
            </label>
          )}
        </div>
      </Card>

      <Card>
        {filtered.length === 0 ? (
          <EmptyState
            icon={Users}
            {...getListEmptyState({
              entity: 'راننده‌ای',
              hasRecords: Boolean(drivers?.length),
              hasFilters: Boolean(search.trim() || filterBranch || filterPosition),
              archived: showArchived,
            })}
            action={(search.trim() || filterBranch || filterPosition) ? (
              <Button variant="secondary" size="sm" onClick={() => {
                setSearch('');
                setFilterBranch('');
                setFilterPosition('');
                setSearchParams((current) => {
                  const next = new URLSearchParams(current);
                  next.delete('branch');
                  return next;
                });
              }}>
                پاک کردن جستجو و فیلترها
              </Button>
            ) : null}
          />
        ) : (
          <>
          <div className="grid grid-cols-1 gap-3 lg:hidden">
            {filtered.map((d) => {
              const positionLabel = positions.find((p) => p.value === d.position)?.label || d.position;
              return (
                <article key={d.id} className="rounded-card border border-border-base bg-bg-base p-3">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="font-medium text-text-primary">{d.full_name || `${d.first_name} ${d.last_name}`}</div>
                      {d.is_archived && <div className="mt-1 text-[10px] text-text-muted">بایگانی‌شده</div>}
                      <div className="mt-1 font-mono text-xs text-text-muted">{d.personnel_code || '—'}</div>
                    </div>
                    <ActionMenu items={getMenuItems(d)} />
                  </div>
                  <div className="mt-3 grid grid-cols-2 gap-3 border-t border-border-base pt-3 text-xs">
                    <div><div className="text-text-muted">تماس</div><div className="mt-1 font-mono text-text-primary">{d.mobile || '—'}</div></div>
                    <div><div className="text-text-muted">سمت</div><div className="mt-1 text-text-primary">{positionLabel}</div></div>
                    <div><div className="text-text-muted">گواهینامه</div><div className="mt-1 font-mono text-text-primary">{d.license_number || '—'}</div><div className="mt-1 text-text-primary">{licenseTypeLabels[d.license_type] || (d.license_type === 'heavy' ? 'تخصصی سنگین (قدیمی)' : '—')}</div>{d.license_expiry && <div className="mt-1 text-[10px] text-text-muted">انقضا: {toJalali(d.license_expiry)}</div>}</div>
                    {showBranchColumn && <div><div className="text-text-muted">شعبه</div><div className="mt-1 text-text-primary">{d.branch_name || '—'}</div></div>}
                  </div>
                </article>
              );
            })}
          </div>
          <div className="hidden w-full min-w-0 overflow-x-auto lg:block">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border-base">
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">نام</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">تماس</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">سمت</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">گواهینامه</th>
                  {showBranchColumn && (
                    <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">شعبه</th>
                  )}
                  <th className="w-12"></th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((d) => {
                  const positionLabel = positions.find((p) => p.value === d.position)?.label || d.position;

                  return (
                    <tr
                      key={d.id}
                      className="border-b border-border-base last:border-0 hover:bg-bg-hover transition-colors"
                    >
                      <td className="py-3 px-4">
                        <div className="flex items-center gap-3">
                          <div className="w-8 h-8 rounded-full bg-brand-900/40 flex items-center justify-center text-brand-400 font-bold text-xs flex-shrink-0">
                            {d.first_name?.[0] || 'ر'}
                          </div>
                          <div>
                            <div className="font-medium text-text-primary">
                              {d.full_name || `${d.first_name} ${d.last_name}`}
                            </div>
                            {d.is_archived && <div className="text-[10px] text-text-muted">بایگانی‌شده</div>}
                            <div className="text-[10px] text-text-muted font-mono">
                              {d.personnel_code || '—'}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="py-3 px-4">
                        <div className="flex items-center gap-1.5 text-text-secondary font-mono text-xs">
                          <Phone size={12} className="text-text-muted" />
                          {d.mobile}
                        </div>
                      </td>
                      <td className="py-3 px-4 text-text-secondary text-xs">{positionLabel}</td>
                      <td className="py-3 px-4">
                        <div className="flex items-center gap-1.5 text-text-secondary font-mono text-xs">
                          <CreditCard size={12} className="text-text-muted" />
                          {d.license_number || '—'}
                        </div>
                        <div className="text-xs text-text-secondary mt-1">
                          {licenseTypeLabels[d.license_type] || (d.license_type === 'heavy' ? 'تخصصی سنگین (قدیمی)' : '—')}
                        </div>
                        {d.license_expiry && (
                          <div className="text-[10px] text-text-muted mt-0.5">
                            انقضا: {toJalali(d.license_expiry)}
                          </div>
                        )}
                      </td>
                      {showBranchColumn && (
                        <td className="py-3 px-4 text-text-secondary text-xs">
                          {d.branch_name || '—'}
                        </td>
                      )}
                      <td className="py-3 px-2">
                        <ActionMenu items={getMenuItems(d)} />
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

      {assignmentModalOpen && assignmentDriver && (
        <Modal
          open={assignmentModalOpen}
          onClose={() => {
            setAssignmentModalOpen(false);
            setAssignmentDriver(null);
            setDriverAssignments([]);
            setAssignmentsError('');
            setAssignmentsLoading(false);
          }}
          title={`${canEdit ? 'تخصیص خودرو' : 'سوابق تخصیص راننده'} — ${assignmentDriver.first_name} ${assignmentDriver.last_name}`}
          size="lg"
        >
          <div className="space-y-5">
            <div className="text-xs text-text-muted">
              تخصیص‌ها به‌صورت تاریخی ذخیره می‌شوند و بازه‌های زمانی یک خودرو نباید با هم تداخل داشته باشند.
            </div>

            {assignmentsLoading && <div className="py-4 text-center text-sm text-text-muted">در حال دریافت سوابق تخصیص...</div>}
            {assignmentsError && (
              <div className="rounded-lg border border-border-base p-3 text-sm text-text-secondary">
                <div>{assignmentsError}</div>
                <Button variant="secondary" size="sm" onClick={() => openDriverAssignmentHistory(assignmentDriver)}>تلاش دوباره</Button>
              </div>
            )}
            {!assignmentsLoading && !assignmentsError && driverAssignments.length === 0 && (
              <div className="py-4 text-center text-sm text-text-muted">برای این راننده سابقهٔ تخصیصی ثبت نشده است.</div>
            )}
            {!assignmentsLoading && !assignmentsError && driverAssignments.length > 0 && (
              <div className="space-y-2">
                <h4 className="text-xs font-medium text-text-muted">سوابق تخصیص</h4>
                {driverAssignments.map((assignment) => (
                  <div key={assignment.id} className="flex items-center justify-between gap-3 rounded-lg border border-border-base p-3">
                    <div>
                      <div data-latin-digits="true" className="text-sm text-text-primary">{assignment.vehicle_plate}</div>
                      <div className="text-[11px] text-text-muted">
                        شروع: {formatJalaliDateTime(assignment.started_at)}
                        {' · '}
                        پایان: {assignment.ended_at ? formatJalaliDateTime(assignment.ended_at) : 'فعال'}
                      </div>
                    </div>
                    {canEdit && !assignmentsLoading && !assignmentsError && !assignment.ended_at && (
                      <Button
                        variant="secondary"
                        size="sm"
                        icon={X}
                        onClick={() => handleEndAssignment(assignment)}
                      >
                        پایان تخصیص
                      </Button>
                    )}
                  </div>
                ))}
              </div>
            )}

            {canEdit && <>
            <div className="border-t border-border-base" />

            <Form onSubmit={handleCreateAssignment} className="space-y-4">
              {vehiclesError && <ErrorState error={vehiclesError} onRetry={refetchVehicles} compact />}
              {branchesError && <ErrorState error={branchesError} onRetry={refetchBranches} compact />}
              <h4 className="text-xs font-medium text-text-muted">تخصیص جدید</h4>
              <Select
                label="خودرو"
                placeholder="انتخاب خودرو..."
                value={assignmentVehicle}
                onChange={(e) => setAssignmentVehicle(e.target.value)}
                options={(vehicles || [])
                  .filter((vehicle) =>
                    vehicle.organization === assignmentDriver.organization &&
                    vehicle.branch === assignmentDriver.branch
                  )
                  .map((vehicle) => ({
                    value: vehicle.id,
                    label: vehicle.plate,
                  }))}
              />
              <JalaliDatePicker
                label="تاریخ و ساعت شروع تخصیص"
                value={assignmentStartDate}
                onChange={setAssignmentStartDate}
                showTime
                timeValue={assignmentStartTime}
                onTimeChange={setAssignmentStartTime}
                required
              />
              <div className="flex justify-end gap-2">
                <Button
                  variant="secondary"
                  type="button"
                  onClick={() => setAssignmentModalOpen(false)}
                >
                  بستن
                </Button>
                <Button type="submit" disabled={assignmentSaving || vehiclesLoading || Boolean(vehiclesError) || !assignmentVehicle || !assignmentStartDate || !assignmentStartTime}>
                  {assignmentSaving ? 'در حال ذخیره...' : 'ثبت تخصیص'}
                </Button>
              </div>
            </Form>
            </>}
          </div>
        </Modal>
      )}

      {canEdit && (
        <Modal
          open={modalOpen}
          onClose={() => {
            setModalOpen(false);
            setEditingDriver(null);
          }}
          title={editingDriver ? 'ویرایش راننده' : 'افزودن راننده'}
          size="lg"
          footer={
            <>
              <Button variant="secondary" onClick={() => {
                setModalOpen(false);
                setEditingDriver(null);
              }} disabled={saving}>
                انصراف
              </Button>
              <Button type="submit" form="add-driver-form" disabled={saving || Boolean(branchesError) || (isSiteAdmin && Boolean(organizationsError))}>
                {saving ? 'در حال ذخیره...' : 'ذخیره'}
              </Button>
            </>
          }
        >
          <Form id="add-driver-form" onSubmit={handleSubmit} className="space-y-5">
            {branchesError && <ErrorState error={branchesError} onRetry={refetchBranches} compact />}
            {organizationsError && <ErrorState error={organizationsError} onRetry={refetchOrganizations} compact />}

            <div>
              <h4 className="text-xs font-medium text-text-muted mb-3">اطلاعات هویتی</h4>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <Input
                  label="نام"
                  value={form.first_name}
                  onChange={(e) => setForm({ ...form, first_name: e.target.value })}
                  required
                />
                <Input
                  label="نام خانوادگی"
                  value={form.last_name}
                  onChange={(e) => setForm({ ...form, last_name: e.target.value })}
                  required
                />
                <Input
                  label="کد ملی"
                  value={form.national_id}
                  onChange={(e) => setForm({ ...form, national_id: e.target.value })}
                  placeholder="۱۰ رقم"
                  maxLength={10}
                  inputMode="numeric"
                  autoComplete="off"
                />
                <Input
                  label="موبایل"
                  value={form.mobile}
                  onChange={(e) => setForm({ ...form, mobile: e.target.value })}
                  placeholder="۰۹xxxxxxxxx"
                  maxLength={11}
                  inputMode="numeric"
                  autoComplete="off"
                  required
                />
              </div>
            </div>

            <div className="border-t border-border-base" />

            <div>
              <h4 className="text-xs font-medium text-text-muted mb-3">اطلاعات استخدامی</h4>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <Input
                  label="کد پرسنلی"
                  value={form.personnel_code}
                  onChange={(e) => setForm({ ...form, personnel_code: e.target.value })}
                />
                <Select
                  label="سمت"
                  placeholder="انتخاب کنید..."
                  value={form.position}
                  onChange={(e) => setForm({ ...form, position: e.target.value })}
                  options={positions}
                />
                {isSiteAdmin && !editingDriver && (
                  <Select
                    label="شرکت"
                    placeholder="ابتدا شرکت را انتخاب کنید..."
                    value={form.organization}
                    onChange={(e) => setForm({ ...form, organization: e.target.value, branch: '' })}
                    options={organizationOptions}
                    required
                  />
                )}
                {(isMainUser || isSiteAdmin) && (
                  <Select
                    label="شعبه (اختیاری)"
                    placeholder="بدون انتخاب شعبه"
                    value={form.branch}
                    onChange={(e) => setForm({ ...form, branch: e.target.value })}
                    options={branchOptions}
                  />
                )}
              </div>
            </div>

            <div className="border-t border-border-base" />

            <div>
              <h4 className="text-xs font-medium text-text-muted mb-3">اطلاعات گواهینامه</h4>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <Input
                  label="شماره گواهینامه"
                  value={form.license_number}
                  onChange={(e) => setForm({ ...form, license_number: e.target.value })}
                />
                <Select
                  label="نوع گواهینامه"
                  placeholder="انتخاب کنید..."
                  value={form.license_type}
                  onChange={(e) => setForm({ ...form, license_type: e.target.value })}
                  options={licenseTypes}
                />
                <JalaliDatePicker
                  label="تاریخ انقضا"
                  value={form.license_expiry}
                  onChange={(val) => setForm({ ...form, license_expiry: val })}
                />
              </div>
            </div>

          </Form>
        </Modal>
      )}

    </div>
  );
}
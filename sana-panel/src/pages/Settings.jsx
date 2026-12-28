import { useEffect, useRef, useState } from 'react';
import {
  Plus, Pencil, Camera, Mail, Phone,
  Shield, Smartphone, Building2, MapPin, Globe,
  Globe as GlobeIcon, Database, Server, Copy,
} from 'lucide-react';
import PageHeader from '../components/PageHeader';
import Card from '../components/Card';
import Badge from '../components/Badge';
import Button from '../components/Button';
import Input from '../components/Input';
import Modal from '../components/Modal';
import ActionMenu from '../components/ActionMenu';
import SettingsNav from '../components/SettingsNav';
import { useAuth } from '../context/AuthContext';
import { authAPI } from '../api/services/auth';
import { organizationsAPI, branchesAPI } from '../api/services/organizations';
import { alertsAPI, deviceModelsAPI } from '../api/services/fleet';
import apiClient, { getAuthToken } from '../api/client';
import { MAP_PROVIDERS } from '../../../sana-map/src/config';
import { fetchAllPages } from '../utils/fetchAllPages';

export default function Settings() {
  const [section, setSection] = useState('profile');
  const { isSiteAdmin, isMainUser } = useAuth();

  return (
    <div className="space-y-6">

      <PageHeader
        title="تنظیمات"
        subtitle={
          isSiteAdmin
            ? 'مدیریت پروفایل، سازمان‌ها و تنظیمات سامانه'
            : isMainUser
              ? 'مدیریت پروفایل و تنظیمات سازمان'
              : 'مدیریت پروفایل و اعلان‌ها'
        }
      />

      <div className="grid grid-cols-1 lg:grid-cols-[240px_1fr] gap-6">

        <SettingsNav active={section} onChange={setSection} />

        <div>
          {section === 'profile'        && <ProfileSection />}
          {section === 'security'       && <SecuritySection />}
          {section === 'organization'   && <OrganizationSection />}
          {section === 'branches'       && <BranchesSection />}
          {section === 'notifications'  && <NotificationsSection />}
          {section === 'system' && isSiteAdmin && <SystemSection />}
        </div>

      </div>

    </div>
  );
}

const mapProfileData = (data) => ({
  firstName: data.first_name || '',
  lastName: data.last_name || '',
  email: data.email || '',
  mobile: data.mobile || '',
});

/* ============ پروفایل ============ */

function ProfileSection() {
  const { user, updateUser } = useAuth();
  const [form, setForm] = useState({
    firstName: user?.first_name || '',
    lastName: user?.last_name || '',
    email: user?.email || '',
    mobile: user?.mobile || '',
  });
  const [savedForm, setSavedForm] = useState(form);
  const [loading, setLoading] = useState(true);
  const [profileLoaded, setProfileLoaded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  const roleLabels = {
    site_admin: 'ادمین کل سایت',
    main_user: 'مدیر شرکت',
    branch_manager: 'مدیر شعبه',
    personal_user: 'کاربر شخصی',
  };

  useEffect(() => {
    let active = true;

    authAPI.me()
      .then((data) => {
        if (!active) return;
        const profileData = mapProfileData(data);
        setForm(profileData);
        setSavedForm(profileData);
        setProfileLoaded(true);
      })
      .catch(() => {
        if (!active) return;
        setError('دریافت اطلاعات پروفایل با خطا مواجه شد.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, []);

  const handleChange = (field, value) => {
    setForm((current) => ({ ...current, [field]: value }));
    setError('');
    setSuccess('');
  };

  const handleCancel = () => {
    setForm(savedForm);
    setError('');
    setSuccess('');
  };

  const handleSave = async () => {
    setSaving(true);
    setError('');
    setSuccess('');

    try {
      const updatedUser = await authAPI.updateProfile({
        first_name: form.firstName,
        last_name: form.lastName,
        email: form.email,
        mobile: form.mobile,
      });
      const profileData = mapProfileData(updatedUser);
      setForm(profileData);
      setSavedForm(profileData);
      updateUser(updatedUser);
      setSuccess('اطلاعات پروفایل با موفقیت ذخیره شد.');
    } catch (requestError) {
      const responseData = requestError.response?.data;
      const firstError = responseData && Object.values(responseData).flat()[0];
      setError(firstError || 'ذخیره اطلاعات پروفایل انجام نشد. دوباره تلاش کنید.');
    } finally {
      setSaving(false);
    }
  };

  const initials = form.firstName.trim().charAt(0) || user?.username?.charAt(0) || '?';
  const roleLabel = roleLabels[user?.role] || '—';

  return (
    <Card title="پروفایل من" subtitle="اطلاعات شخصی و تماس">
      <div className="space-y-6">
        <div className="flex items-center gap-5">
          <div className="relative">
            <div className="w-20 h-20 rounded-full bg-brand-500 flex items-center justify-center text-bg-base text-2xl font-bold">
              {initials}
            </div>
            <div className="absolute bottom-0 left-0 w-7 h-7 rounded-full bg-bg-overlay border border-border-base flex items-center justify-center">
              <Camera size={14} className="text-text-secondary" />
            </div>
          </div>
          <div>
            <h3 className="text-base font-semibold text-text-primary">
              {form.firstName} {form.lastName}
            </h3>
            <p className="text-xs text-text-muted mt-0.5">{roleLabel}</p>
          </div>
        </div>

        <div className="border-t border-border-base" />

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <Input
            label="نام"
            value={form.firstName}
            onChange={(event) => handleChange('firstName', event.target.value)}
            disabled={loading || saving || !profileLoaded}
          />
          <Input
            label="نام خانوادگی"
            value={form.lastName}
            onChange={(event) => handleChange('lastName', event.target.value)}
            disabled={loading || saving || !profileLoaded}
          />
          <Input
            label="ایمیل"
            icon={Mail}
            type="email"
            value={form.email}
            onChange={(event) => handleChange('email', event.target.value)}
            disabled={loading || saving || !profileLoaded}
          />
          <Input
            label="موبایل"
            icon={Phone}
            type="tel"
            value={form.mobile}
            onChange={(event) => handleChange('mobile', event.target.value)}
            disabled={loading || saving || !profileLoaded}
          />
        </div>

        {error && <p className="text-sm text-danger">{error}</p>}
        {success && <p className="text-sm text-success">{success}</p>}

        <div className="flex items-center justify-end gap-2 pt-4 border-t border-border-base">
          <Button variant="secondary" onClick={handleCancel} disabled={loading || saving || !profileLoaded}>
            انصراف
          </Button>
          <Button data-testid="profile-save-button" onClick={handleSave} disabled={loading || saving || !profileLoaded}>
            {saving ? 'در حال ذخیره...' : 'ذخیره تغییرات'}
          </Button>
        </div>
      </div>
    </Card>
  );
}

/* ============ امنیت ============ */

function SecuritySection() {
  const { logout } = useAuth();
  const [oldPassword, setOldPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  const resetForm = () => {
    setOldPassword('');
    setNewPassword('');
    setConfirmPassword('');
    setError('');
    setSuccess('');
  };

  const handleChangePassword = async () => {
    setError('');
    setSuccess('');

    if (!oldPassword || !newPassword || !confirmPassword) {
      setError('لطفاً هر سه فیلد رمز عبور را تکمیل کنید.');
      return;
    }
    if (newPassword.length < 8) {
      setError('رمز عبور جدید باید حداقل ۸ کاراکتر باشد.');
      return;
    }
    if (newPassword !== confirmPassword) {
      setError('تکرار رمز عبور جدید با آن مطابقت ندارد.');
      return;
    }
    if (oldPassword === newPassword) {
      setError('رمز عبور جدید باید با رمز فعلی متفاوت باشد.');
      return;
    }

    setSaving(true);
    try {
      await authAPI.changePassword(oldPassword, newPassword);
      // The server has already revoked every session; clear this browser locally.
      await logout({ revokeServer: false });
    } catch (requestError) {
      const data = requestError.response?.data;
      const firstError = data && Object.values(data).flat().find((item) => typeof item === 'string');
      setError(firstError || 'تغییر رمز عبور انجام نشد. لطفاً دوباره تلاش کنید.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-6">

      <Card title="تغییر رمز عبور" subtitle="برای امنیت بیشتر، رمز قوی انتخاب کنید">
        <div className="space-y-4">
          <Input
            type="password"
            label="رمز فعلی"
            icon={Shield}
            value={oldPassword}
            onChange={(event) => { setOldPassword(event.target.value); setError(''); setSuccess(''); }}
            disabled={saving}
            autoComplete="current-password"
          />
          <Input
            type="password"
            label="رمز جدید"
            icon={Shield}
            value={newPassword}
            onChange={(event) => { setNewPassword(event.target.value); setError(''); setSuccess(''); }}
            disabled={saving}
            autoComplete="new-password"
          />
          <Input
            type="password"
            label="تکرار رمز جدید"
            icon={Shield}
            value={confirmPassword}
            onChange={(event) => { setConfirmPassword(event.target.value); setError(''); setSuccess(''); }}
            disabled={saving}
            autoComplete="new-password"
          />

          {error && <p role="alert" className="text-sm text-danger">{error}</p>}
          {success && <p role="status" className="text-sm text-success">{success}</p>}

          <div className="flex items-center justify-end gap-2 pt-4 border-t border-border-base">
            <Button variant="secondary" onClick={resetForm} disabled={saving}>
              انصراف
            </Button>
            <Button onClick={handleChangePassword} disabled={saving}>
              {saving ? 'در حال تغییر رمز...' : 'تغییر رمز'}
            </Button>
          </div>
        </div>
      </Card>

      <Card title="احراز هویت دو مرحله‌ای" subtitle="لایه امنیتی اضافه برای حساب شما">
        <div className="flex items-start gap-4 p-4 bg-bg-base border border-border-base rounded-field">
          <div className="w-10 h-10 rounded-field bg-bg-hover flex items-center justify-center flex-shrink-0">
            <Smartphone size={18} className="text-text-secondary" />
          </div>
          <div className="flex-1">
            <h4 className="text-sm font-medium text-text-primary mb-1">
              احراز هویت دو مرحله‌ای فعال نیست
            </h4>
            <p className="text-xs text-text-muted mb-3">
              این قابلیت هنوز برای حساب‌ها فعال نشده است.
            </p>
            <Button size="sm" disabled>فعال‌سازی</Button>
          </div>
        </div>
      </Card>

    </div>
  );
}

/* ============ سازمان ============ */

function OrganizationSection() {
  const { isSiteAdmin } = useAuth();
  const [organizations, setOrganizations] = useState([]);
  const [selectedId, setSelectedId] = useState('');
  const [form, setForm] = useState(null);
  const [savedForm, setSavedForm] = useState(null);
  const [logoUrl, setLogoUrl] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  const mapOrganization = (data) => ({
    name: data.name || '',
    registration_number: data.registration_number || '',
    economy_code: data.economy_code || '',
    phone: data.phone || '',
    email: data.email || '',
    website: data.website || '',
    address: data.address || '',
  });

  useEffect(() => {
    let active = true;
    fetchAllPages(organizationsAPI.list)
      .then((items) => {
        if (!active) return;
        setOrganizations(items);
        if (items.length && !isSiteAdmin) {
          setSelectedId(String(items[0].id));
        }
      })
      .catch(() => {
        if (active) setError('دریافت اطلاعات سازمان‌ها با خطا مواجه شد.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [isSiteAdmin]);

  useEffect(() => {
    if (!selectedId) return undefined;
    let active = true;
    // This effect clears stale organization data before requesting the newly selected record.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setLoading(true);
    setForm(null);
    setSavedForm(null);
    setError('');
    setSuccess('');
    organizationsAPI.get(selectedId)
      .then((data) => {
        if (!active) return;
        const mapped = mapOrganization(data);
        setForm(mapped);
        setSavedForm(mapped);
        setLogoUrl(data.logo || '');
      })
      .catch(() => {
        if (active) setError('دریافت اطلاعات سازمان انتخاب‌شده انجام نشد.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [selectedId]);

  const handleChange = (field, value) => {
    setForm((current) => ({ ...current, [field]: value }));
    setError('');
    setSuccess('');
  };

  const handleCancel = () => {
    setForm(savedForm);
    setError('');
    setSuccess('');
  };

  const handleSave = async () => {
    if (!selectedId || !form) return;
    setSaving(true);
    setError('');
    setSuccess('');
    try {
      const updated = await organizationsAPI.patch(selectedId, form);
      const mapped = mapOrganization(updated);
      setForm(mapped);
      setSavedForm(mapped);
      setOrganizations((current) => current.map((item) => (
        String(item.id) === String(updated.id) ? { ...item, ...updated } : item
      )));
      setSuccess('اطلاعات سازمان با موفقیت ذخیره شد.');
    } catch (requestError) {
      const responseData = requestError.response?.data;
      const firstError = responseData && Object.values(responseData).flat().find((item) => typeof item === 'string');
      setError(firstError || 'ذخیره اطلاعات سازمان انجام نشد. دوباره تلاش کنید.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card
      title={isSiteAdmin ? 'اطلاعات سازمان' : 'اطلاعات سازمان شما'}
      subtitle={isSiteAdmin ? 'انتخاب سازمان و ویرایش اطلاعات پایه' : 'اطلاعات پایه سازمان'}
    >
      <div className="space-y-5">
        {isSiteAdmin && (
          <div>
            <label className="block text-sm text-text-secondary mb-2">انتخاب سازمان</label>
            <select
              value={selectedId}
              onChange={(event) => setSelectedId(event.target.value)}
              disabled={loading || saving || organizations.length === 0}
              className="w-full bg-bg-base border border-border-base rounded-field px-4 py-2.5 text-sm text-text-primary focus:outline-none focus:ring-2 focus:ring-brand-500/20"
            >
              <option value="">انتخاب کنید...</option>
              {organizations.map((item) => (
                <option key={item.id} value={item.id}>{item.name} — {item.code}</option>
              ))}
            </select>
          </div>
        )}

        {loading && <p className="text-sm text-text-muted">در حال دریافت اطلاعات سازمان...</p>}
        {!loading && !organizations.length && (
          <p className="text-sm text-text-muted">سازمانی برای این حساب ثبت نشده است.</p>
        )}
        {!loading && isSiteAdmin && organizations.length > 0 && !selectedId && (
          <p className="text-sm text-text-muted">برای مشاهده و ویرایش، یک سازمان انتخاب کنید.</p>
        )}

        {form && !loading && (
          <>
            <div className="flex items-center gap-4">
              <div className="w-16 h-16 rounded-card bg-bg-base border border-border-base flex items-center justify-center overflow-hidden">
                {logoUrl
                  ? <img src={logoUrl} alt="لوگوی سازمان" className="w-full h-full object-contain" />
                  : <Building2 size={28} className="text-text-muted" />}
              </div>
              <div>
                <h3 className="text-sm font-medium text-text-primary">لوگوی سازمان</h3>
                <p className="text-xs text-text-muted mt-1">نمایش لوگوی ثبت‌شده</p>
              </div>
            </div>

            <div className="border-t border-border-base" />

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <Input label="نام سازمان" value={form.name} onChange={(event) => handleChange('name', event.target.value)} disabled={saving} />
              <Input label="شماره ثبت" value={form.registration_number} onChange={(event) => handleChange('registration_number', event.target.value)} disabled={saving} />
              <Input label="کد اقتصادی" value={form.economy_code} onChange={(event) => handleChange('economy_code', event.target.value)} disabled={saving} />
              <Input label="تلفن" icon={Phone} value={form.phone} onChange={(event) => handleChange('phone', event.target.value)} disabled={saving} />
              <Input label="ایمیل" icon={Mail} type="email" value={form.email} onChange={(event) => handleChange('email', event.target.value)} disabled={saving} />
              <Input label="وبسایت" icon={Globe} value={form.website} onChange={(event) => handleChange('website', event.target.value)} disabled={saving} />
            </div>

            <Input label="آدرس" icon={MapPin} value={form.address} onChange={(event) => handleChange('address', event.target.value)} disabled={saving} />

            {error && <p role="alert" className="text-sm text-danger">{error}</p>}
            {success && <p role="status" className="text-sm text-success">{success}</p>}

            <div className="flex items-center justify-end gap-2 pt-4 border-t border-border-base">
              <Button variant="secondary" onClick={handleCancel} disabled={saving || !savedForm}>
                انصراف
              </Button>
              <Button onClick={handleSave} disabled={saving || loading}>
                {saving ? 'در حال ذخیره...' : 'ذخیره تغییرات'}
              </Button>
            </div>
          </>
        )}
        {error && !form && <p role="alert" className="text-sm text-danger">{error}</p>}
      </div>
    </Card>
  );
}

/* ============ شعبه‌ها ============ */

function BranchesSection() {
  const { isSiteAdmin, isMainUser } = useAuth();
  const [branches, setBranches] = useState([]);
  const [organizations, setOrganizations] = useState([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [editingBranch, setEditingBranch] = useState(null);
  const [form, setForm] = useState({
    organization: '',
    name: '',
    code: '',
    phone: '',
    address: '',
    status: 'active',
  });
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  const loadBranches = async () => {
    const items = await fetchAllPages(branchesAPI.list);
    setBranches(items);
  };

  useEffect(() => {
    let active = true;
    Promise.all([
      fetchAllPages(branchesAPI.list),
      isSiteAdmin ? fetchAllPages(organizationsAPI.list) : Promise.resolve([]),
    ])
      .then(([branchItems, organizationItems]) => {
        if (!active) return;
        setBranches(branchItems);
        setOrganizations(organizationItems);
      })
      .catch(() => {
        if (active) setError('دریافت اطلاعات شعبه‌ها ناموفق بود. دوباره تلاش کنید.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [isSiteAdmin]);

  const openCreate = () => {
    setEditingBranch(null);
    setForm({
      organization: '',
      name: '',
      code: '',
      phone: '',
      address: '',
      status: 'active',
    });
    setError('');
    setSuccess('');
    setModalOpen(true);
  };

  const openEdit = (branch) => {
    setEditingBranch(branch);
    setForm({
      organization: branch.organization ? String(branch.organization) : '',
      name: branch.name || '',
      code: branch.code || '',
      phone: branch.phone || '',
      address: branch.address || '',
      status: branch.status || 'active',
    });
    setError('');
    setSuccess('');
    setModalOpen(true);
  };

  const handleSave = async () => {
    if (!form.name.trim() || !form.code.trim()) {
      setError('نام و کد شعبه الزامی است.');
      return;
    }
    if (isSiteAdmin && !editingBranch && !form.organization) {
      setError('برای ایجاد شعبه، ابتدا سازمان را انتخاب کنید.');
      return;
    }

    const payload = {
      name: form.name.trim(),
      code: form.code.trim(),
      phone: form.phone.trim(),
      address: form.address.trim(),
      status: form.status,
    };
    if (isSiteAdmin && !editingBranch) {
      payload.organization = Number(form.organization);
    }

    setSaving(true);
    setError('');
    setSuccess('');
    try {
      if (editingBranch) {
        await branchesAPI.patch(editingBranch.id, payload);
      } else {
        await branchesAPI.create(payload);
      }
      setModalOpen(false);
      setSuccess(editingBranch ? 'اطلاعات شعبه با موفقیت ویرایش شد.' : 'شعبه با موفقیت ثبت شد.');
      try {
        await loadBranches();
      } catch {
        setError('اطلاعات ذخیره شد، اما تازه‌سازی فهرست شعبه‌ها انجام نشد. صفحه را دوباره بارگذاری کنید.');
      }
    } catch (requestError) {
      const data = requestError.response?.data;
      const firstError = data && Object.values(data).flat().find((item) => typeof item === 'string');
      setError(firstError || 'ذخیره اطلاعات شعبه انجام نشد. دوباره تلاش کنید.');
    } finally {
      setSaving(false);
    }
  };

  const toggleBranchStatus = async (branch) => {
    const nextStatus = branch.status === 'active' ? 'inactive' : 'active';
    const confirmation = nextStatus === 'inactive'
      ? 'آیا از غیرفعال‌کردن این شعبه مطمئن هستید؟'
      : 'آیا می‌خواهید این شعبه دوباره فعال شود؟';
    if (!window.confirm(confirmation)) return;

    setError('');
    setSuccess('');
    try {
      await branchesAPI.patch(branch.id, { status: nextStatus });
      setSuccess(nextStatus === 'active' ? 'شعبه فعال شد.' : 'شعبه غیرفعال شد.');
      try {
        await loadBranches();
      } catch {
        setError('وضعیت شعبه ذخیره شد، اما تازه‌سازی فهرست انجام نشد. صفحه را دوباره بارگذاری کنید.');
      }
    } catch (requestError) {
      const data = requestError.response?.data;
      const firstError = data && Object.values(data).flat().find((item) => typeof item === 'string');
      setError(firstError || 'تغییر وضعیت شعبه انجام نشد.');
    }
  };

  const getMenuItems = (branch) => [
    { label: 'ویرایش اطلاعات', icon: Pencil, onClick: () => openEdit(branch) },
    {
      label: branch.status === 'active' ? 'غیرفعال‌کردن شعبه' : 'فعال‌کردن شعبه',
      onClick: () => toggleBranchStatus(branch),
    },
  ];

  return (
    <>
      <Card
        title="شعبه‌ها"
        subtitle={loading ? 'در حال دریافت فهرست شعبه‌ها…' : `${branches.length.toLocaleString('fa-IR')} شعبه ثبت شده`}
        action={
          (isSiteAdmin || isMainUser) && (
            <Button size="sm" icon={Plus} onClick={openCreate} disabled={loading}>
              افزودن شعبه
            </Button>
          )
        }
      >
        <div className="space-y-4">
          {error && !modalOpen && <p role="alert" className="text-sm text-danger">{error}</p>}
          {success && <p role="status" className="text-sm text-success">{success}</p>}
          {loading ? (
            <p className="py-8 text-center text-sm text-text-muted">در حال دریافت اطلاعات…</p>
          ) : branches.length === 0 ? (
            <p className="py-8 text-center text-sm text-text-muted">هنوز شعبه‌ای برای این سازمان ثبت نشده است.</p>
          ) : (
            <div className="w-full min-w-0 overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border-base">
                    <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">نام شعبه</th>
                    <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">کد</th>
                    {isSiteAdmin && <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">سازمان</th>}
                    <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">مدیر شعبه</th>
                    <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">تلفن</th>
                    <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">منابع</th>
                    <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">وضعیت</th>
                    <th className="w-12" />
                  </tr>
                </thead>
                <tbody>
                  {branches.map((branch) => (
                    <tr key={branch.id} className="border-b border-border-base last:border-0 hover:bg-bg-hover transition-colors">
                      <td className="py-3 px-4 font-medium text-text-primary">{branch.name}</td>
                      <td className="py-3 px-4 text-text-secondary font-mono text-xs">{branch.code}</td>
                      {isSiteAdmin && <td className="py-3 px-4 text-text-secondary text-xs">{branch.organization_name || '—'}</td>}
                      <td className="py-3 px-4 text-text-secondary text-xs">{branch.manager_name || <span className="text-text-muted">تعیین نشده</span>}</td>
                      <td className="py-3 px-4 text-text-secondary font-mono text-xs">{branch.phone || '—'}</td>
                      <td className="py-3 px-4">
                        <div className="flex items-center gap-3 text-[10px] text-text-muted">
                          <span>🚗 {Number(branch.vehicles_count || 0).toLocaleString('fa-IR')}</span>
                          <span>📡 {Number(branch.devices_count || 0).toLocaleString('fa-IR')}</span>
                          <span>👤 {Number(branch.drivers_count || 0).toLocaleString('fa-IR')}</span>
                        </div>
                      </td>
                      <td className="py-3 px-4">
                        <Badge variant={branch.status === 'active' ? 'success' : 'muted'}>
                          {branch.status === 'active' ? 'فعال' : 'غیرفعال'}
                        </Badge>
                      </td>
                      <td className="py-3 px-2">
                        {(isSiteAdmin || isMainUser) && <ActionMenu items={getMenuItems(branch)} />}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </Card>

      <Modal
        open={modalOpen}
        onClose={() => !saving && setModalOpen(false)}
        title={editingBranch ? 'ویرایش اطلاعات شعبه' : 'افزودن شعبه'}
        footer={
          <>
            <Button variant="secondary" onClick={() => setModalOpen(false)} disabled={saving}>انصراف</Button>
            <Button onClick={handleSave} disabled={saving}>
              {saving ? 'در حال ذخیره…' : 'ذخیره'}
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          {isSiteAdmin && (
            <div>
              <label htmlFor="branch-organization" className="mb-2 block text-sm text-text-secondary">سازمان</label>
              <select
                id="branch-organization"
                value={form.organization}
                onChange={(event) => setForm((current) => ({ ...current, organization: event.target.value }))}
                disabled={saving || Boolean(editingBranch)}
                className="w-full rounded-field border border-border-base bg-bg-elevated px-4 py-3 text-sm text-text-primary disabled:opacity-60"
              >
                <option value="">انتخاب سازمان</option>
                {organizations.map((organization) => (
                  <option key={organization.id} value={organization.id}>{organization.name} — {organization.code}</option>
                ))}
              </select>
            </div>
          )}
          <Input label="نام شعبه" value={form.name} onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))} disabled={saving} />
          <Input label="کد شعبه" value={form.code} onChange={(event) => setForm((current) => ({ ...current, code: event.target.value }))} disabled={saving} />
          <Input label="تلفن" icon={Phone} value={form.phone} onChange={(event) => setForm((current) => ({ ...current, phone: event.target.value }))} disabled={saving} />
          <Input label="آدرس" icon={MapPin} value={form.address} onChange={(event) => setForm((current) => ({ ...current, address: event.target.value }))} disabled={saving} />
          <div>
            <label htmlFor="branch-status" className="mb-2 block text-sm text-text-secondary">وضعیت شعبه</label>
            <select
              id="branch-status"
              value={form.status}
              onChange={(event) => setForm((current) => ({ ...current, status: event.target.value }))}
              disabled={saving}
              className="w-full rounded-field border border-border-base bg-bg-elevated px-4 py-3 text-sm text-text-primary disabled:opacity-60"
            >
              <option value="active">فعال</option>
              <option value="inactive">غیرفعال</option>
            </select>
          </div>
          {error && <p role="alert" className="text-sm text-danger">{error}</p>}
        </div>
      </Modal>
    </>
  );
}

/* ============ اعلان‌ها ============ */

const personalNotificationTypes = [
  { id: 'commandResult', label: 'نتیجه اجرای فرمان', description: 'نتیجه اجرای فرمان دستگاه' },
  { id: 'deviceOnline', label: 'اتصال مجدد دستگاه', description: 'برقراری دوباره ارتباط دستگاه' },
  { id: 'deviceUnknown', label: 'وضعیت ارتباط نامشخص', description: 'نامشخص بودن وضعیت ارتباط' },
  { id: 'deviceOffline', label: 'قطع ارتباط دستگاه', description: 'قطع ارتباط دستگاه' },
  { id: 'deviceInactive', label: 'عدم فعالیت دستگاه', description: 'ارسال نشدن موقعیت برای مدت طولانی' },
  { id: 'queuedCommandSent', label: 'ارسال فرمان در صف', description: 'قرار گرفتن فرمان در صف ارسال' },
  { id: 'deviceMoving', label: 'شروع حرکت', description: 'آغاز حرکت خودرو' },
  { id: 'deviceStopped', label: 'توقف خودرو', description: 'توقف خودرو' },
  { id: 'deviceOverspeed', label: 'سرعت غیرمجاز', description: 'عبور سرعت از حد مجاز' },
  { id: 'overspeed', label: 'سرعت غیرمجاز', description: 'ثبت رویداد سرعت غیرمجاز' },
  { id: 'deviceFuelDrop', label: 'کاهش ناگهانی سوخت', description: 'کاهش ناگهانی سطح سوخت' },
  { id: 'deviceFuelIncrease', label: 'افزایش ناگهانی سوخت', description: 'افزایش ناگهانی سطح سوخت' },
  { id: 'geofenceEnter', label: 'ورود به محدوده', description: 'ورود خودرو به محدوده جغرافیایی' },
  { id: 'geofenceExit', label: 'خروج از محدوده', description: 'خروج خودرو از محدوده جغرافیایی' },
  { id: 'geofenceCrossed', label: 'عبور از محدوده', description: 'عبور از مرز محدوده جغرافیایی' },
  { id: 'proximityEnter', label: 'ورود به محدوده نزدیکی', description: 'نزدیک شدن به دستگاه مرتبط' },
  { id: 'proximityExit', label: 'خروج از محدوده نزدیکی', description: 'دور شدن از دستگاه مرتبط' },
  { id: 'unaccompaniedMotion', label: 'حرکت بدون همراه', description: 'تشخیص حرکت دستگاه بدون همراه' },
  { id: 'alarm', label: 'هشدار دستگاه', description: 'هشدار ارسال‌شده از خود دستگاه' },
  { id: 'ignitionOn', label: 'روشن شدن سوئیچ', description: 'روشن شدن سوئیچ خودرو' },
  { id: 'ignitionOff', label: 'خاموش شدن سوئیچ', description: 'خاموش شدن سوئیچ خودرو' },
  { id: 'driverChanged', label: 'تغییر راننده', description: 'تغییر راننده دستگاه' },
  { id: 'media', label: 'رسانه جدید', description: 'دریافت رسانه از دستگاه' },
];

function NotificationsSection() {
  const [disabledTypes, setDisabledTypes] = useState([]);
  const [savedDisabledTypes, setSavedDisabledTypes] = useState([]);
  const [loading, setLoading] = useState(true);
  const [preferencesLoaded, setPreferencesLoaded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  useEffect(() => {
    let active = true;
    alertsAPI.preferences()
      .then((data) => {
        if (!active) return;
        const disabled = Array.isArray(data?.disabled_event_types) ? data.disabled_event_types : [];
        setDisabledTypes(disabled);
        setSavedDisabledTypes(disabled);
        setPreferencesLoaded(true);
      })
      .catch((requestError) => {
        if (active) setError(requestError.response?.data?.detail || 'دریافت تنظیمات اعلان‌ها ناموفق بود.');
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);

  const toggleType = (type) => {
    setDisabledTypes((current) => current.includes(type)
      ? current.filter((item) => item !== type)
      : [...current, type]);
    setError('');
    setSuccess('');
  };

  const handleCancel = () => {
    setDisabledTypes(savedDisabledTypes);
    setError('');
    setSuccess('');
  };

  const handleSave = async () => {
    setSaving(true);
    setError('');
    setSuccess('');
    try {
      const data = await alertsAPI.updatePreferences({ disabled_event_types: disabledTypes });
      const disabled = Array.isArray(data?.disabled_event_types) ? data.disabled_event_types : [];
      setDisabledTypes(disabled);
      setSavedDisabledTypes(disabled);
      setSuccess('تنظیمات اعلان‌ها با موفقیت ذخیره شد.');
      window.dispatchEvent(new Event('sana:personal-alerts-updated'));
    } catch (requestError) {
      setError(requestError.response?.data?.detail || 'ذخیره تنظیمات اعلان‌ها انجام نشد. دوباره تلاش کنید.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <Card title="تنظیمات اعلان‌ها" subtitle="انتخاب رویدادهایی که در مرکز هشدارهای پنل نمایش داده می‌شوند">
      <p role="note" className="mb-4 text-xs leading-6 text-text-muted">
        در حال حاضر فقط نمایش هشدارها در مرکز هشدارها قابل تنظیم است. ارسال اعلان از طریق ایمیل، پیامک و پوش هنوز در سامانه فعال نیست.
      </p>
      <div className="w-full min-w-0 overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-border-base">
              <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">نوع هشدار</th>
              <th className="text-center py-3 px-4 text-xs font-medium text-text-muted">نمایش در مرکز هشدارها</th>
            </tr>
          </thead>
          <tbody>
            {personalNotificationTypes.map((item) => (
              <tr key={item.id} className="border-b border-border-base last:border-0">
                <td className="py-3 px-4">
                  <div className="font-medium text-text-primary text-xs">{item.label}</div>
                  <div className="text-[10px] text-text-muted mt-0.5">{item.description}</div>
                </td>
                <td className="py-3 px-4 text-center">
                  <input
                    type="checkbox"
                    checked={!disabledTypes.includes(item.id)}
                    onChange={() => toggleType(item.id)}
                    disabled={loading || saving || !preferencesLoaded}
                    aria-label={`${item.label} — مرکز هشدارها`}
                    className="w-4 h-4 rounded border-border-base bg-bg-base text-brand-500 focus:ring-brand-500/20 focus:ring-2 cursor-pointer accent-brand-500 disabled:opacity-50"
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {error && <p role="alert" className="mt-4 text-sm text-danger">{error}</p>}
      <div className="flex items-center justify-end gap-2 pt-4 mt-5 border-t border-border-base">
        <Button variant="secondary" onClick={handleCancel} disabled={loading || saving || !preferencesLoaded}>انصراف</Button>
        <Button data-testid="notification-preferences-save-button" onClick={handleSave} disabled={loading || saving || !preferencesLoaded}>
          {saving ? 'در حال ذخیره...' : 'ذخیره تغییرات'}
        </Button>
      </div>
      </Card>
      {success && <p role="status" className="mt-3 text-sm text-success">{success}</p>}
    </>
  );
}

/* ============ تنظیمات سامانه (فقط ادمین) ============ */

function SystemSection() {
  const [settings, setSettings] = useState({
    map_provider: MAP_PROVIDERS.LEAFLET_OSM,
    map_refresh_interval_seconds: 10,
  });
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  useEffect(() => {
    let active = true;
    apiClient.get('/site-settings/')
      .then(({ data }) => {
        if (active) {
          setSettings({
            map_provider: data.map_provider || MAP_PROVIDERS.LEAFLET_OSM,
            map_refresh_interval_seconds: Number(data.map_refresh_interval_seconds) || 10,
          });
        }
      })
      .catch((requestError) => {
        if (active) setError(requestError.response?.data?.detail || 'دریافت تنظیمات سامانه ناموفق بود.');
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);

  const saveSettings = async () => {
    setSaving(true);
    setError('');
    setSuccess('');
    try {
      const { data } = await apiClient.patch('/site-settings/', {
        map_provider: settings.map_provider,
        map_refresh_interval_seconds: Number(settings.map_refresh_interval_seconds),
      });
      setSettings({
        map_provider: data.map_provider,
        map_refresh_interval_seconds: Number(data.map_refresh_interval_seconds),
      });
      setSuccess('تنظیمات با موفقیت ذخیره شد. از این پس نقشه با این مقادیر پیش‌فرض بارگذاری می‌شود.');
    } catch (requestError) {
      const data = requestError.response?.data;
      const detail = data?.detail
        || data?.map_provider?.[0]
        || data?.map_refresh_interval_seconds?.[0]
        || 'ذخیره تنظیمات انجام نشد؛ ارتباط با سرور را بررسی کنید.';
      setError(detail);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-6">
      <Card title="تنظیمات نقشه زنده" subtitle="مقادیر سراسری سامانه؛ ذخیره‌شده در پایگاه داده و قابل استفاده برای همه کاربران">
        <div className="space-y-6">
          {error && <div role="alert" className="rounded-field border border-danger/30 bg-danger/10 px-4 py-3 text-sm text-danger">{error}</div>}
          {success && <div role="status" className="rounded-field border border-success/30 bg-success/10 px-4 py-3 text-sm text-success">{success}</div>}

          <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
            <div className="rounded-card border border-border-base bg-bg-base p-4">
              <div className="mb-3 flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-field bg-brand-500/10 text-brand-400 theme-icon-surface"><GlobeIcon size={19} /></div>
                <div>
                  <h3 className="text-sm font-semibold text-text-primary">ارائه‌دهنده پیش‌فرض نقشه</h3>
                  <p className="mt-1 text-xs text-text-muted">نقشه‌ای که هنگام بازکردن صفحه نقشه زنده نمایش داده می‌شود</p>
                </div>
              </div>
              <label htmlFor="default-map-provider" className="mb-2 block text-sm text-text-secondary">انتخاب نقشه</label>
              <select
                id="default-map-provider"
                value={settings.map_provider}
                disabled={loading || saving}
                onChange={(event) => setSettings((previous) => ({ ...previous, map_provider: event.target.value }))}
                className="w-full rounded-field border border-border-base bg-bg-elevated px-4 py-3 text-sm text-text-primary outline-none transition focus:border-brand-500 disabled:opacity-60"
              >
                <option value={MAP_PROVIDERS.LEAFLET_OSM}>OpenStreetMap</option>
                <option value={MAP_PROVIDERS.NESHAN_LEAFLET}>نشان</option>
                <option value={MAP_PROVIDERS.OPENFREEMAP_LEAFLET}>OpenFreeMap</option>
              </select>
              <p className="mt-2 text-xs leading-6 text-text-muted">این گزینه پیش‌فرض مشترک سایت را تعیین می‌کند. انتخاب موقت داخل صفحه نقشه، تا بارگذاری مجدد همان صفحه اعمال می‌شود.</p>
            </div>

            <div className="rounded-card border border-border-base bg-bg-base p-4">
              <div className="mb-3 flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-field bg-brand-500/10 text-brand-400 theme-icon-surface"><ActivityIcon /></div>
                <div>
                  <h3 className="text-sm font-semibold text-text-primary">بازه به‌روزرسانی خودکار</h3>
                  <p className="mt-1 text-xs text-text-muted">فاصله دریافت دوباره موقعیت دستگاه‌ها از API</p>
                </div>
              </div>
              <label htmlFor="map-refresh-interval" className="mb-2 block text-sm text-text-secondary">فاصله زمانی (ثانیه)</label>
              <div className="flex items-center gap-3">
                <input
                  id="map-refresh-interval"
                  type="number"
                  min="5"
                  max="300"
                  step="1"
                  inputMode="numeric"
                  value={settings.map_refresh_interval_seconds}
                  disabled={loading || saving}
                  onChange={(event) => setSettings((previous) => ({ ...previous, map_refresh_interval_seconds: event.target.value }))}
                  className="w-full rounded-field border border-border-base bg-bg-elevated px-4 py-3 text-sm text-text-primary outline-none transition focus:border-brand-500 disabled:opacity-60"
                />
                <span className="whitespace-nowrap text-sm text-text-muted">ثانیه</span>
              </div>
              <div className="mt-3 flex flex-wrap gap-2 text-xs text-text-muted">
                {[5, 10, 15, 30, 60].map((seconds) => (
                  <button
                    key={seconds}
                    type="button"
                    disabled={loading || saving}
                    onClick={() => setSettings((previous) => ({ ...previous, map_refresh_interval_seconds: seconds }))}
                    className={`rounded-full border px-3 py-1.5 transition ${Number(settings.map_refresh_interval_seconds) === seconds ? 'border-brand-500 bg-brand-500/10 text-brand-400' : 'border-border-base hover:bg-bg-hover'}`}
                  >{seconds.toLocaleString('fa-IR')} ثانیه</button>
                ))}
              </div>
              <p className="mt-2 text-xs leading-6 text-text-muted">مقدار مجاز بین ۵ تا ۳۰۰ ثانیه است. بازه کوتاه‌تر درخواست‌های بیشتری به سرور ارسال می‌کند.</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border-base pt-4">
            <p className="text-xs text-text-muted">تغییرات فقط پس از ذخیره، برای بارگذاری‌های بعدی صفحه نقشه اعمال می‌شوند.</p>
            <Button
              data-testid="system-settings-save"
              onClick={saveSettings}
              pending={saving}
              pendingText="در حال ذخیره…"
              disabled={loading || saving}
            >
              {loading ? 'در حال دریافت…' : 'ذخیره تنظیمات'}
            </Button>
          </div>
        </div>
      </Card>

      <TraccarPortManager />

      <Card title="وضعیت سرور و سرویس‌ها" subtitle="نمای کلی زیرساخت سامانه">
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <div className="flex items-center gap-3 rounded-field border border-border-base bg-bg-base p-4">
            <div className="flex h-10 w-10 items-center justify-center rounded-field bg-success/10 theme-icon-surface"><Server size={18} className="text-success" /></div>
            <div><div className="text-xs text-text-muted">Ingestion Server</div><div className="text-sm font-medium text-text-primary">وضعیت از مانیتورینگ قابل بررسی است</div></div>
          </div>
          <div className="flex items-center gap-3 rounded-field border border-border-base bg-bg-base p-4">
            <div className="flex h-10 w-10 items-center justify-center rounded-field bg-brand-500/10 theme-icon-surface"><Database size={18} className="text-brand-400" /></div>
            <div><div className="text-xs text-text-muted">Database</div><div className="text-sm font-medium text-text-primary">تنظیمات در PostgreSQL ذخیره می‌شود</div></div>
          </div>
          <div className="flex items-center gap-3 rounded-field border border-border-base bg-bg-base p-4">
            <div className="flex h-10 w-10 items-center justify-center rounded-field bg-info/10 theme-icon-surface"><GlobeIcon size={18} className="text-info" /></div>
            <div><div className="text-xs text-text-muted">نقشه پیش‌فرض</div><div className="text-sm font-medium text-text-primary">{settings.map_provider === MAP_PROVIDERS.OPENFREEMAP_LEAFLET ? 'OpenFreeMap' : settings.map_provider === MAP_PROVIDERS.NESHAN_LEAFLET ? 'نشان' : 'OpenStreetMap'}</div></div>
          </div>
        </div>
      </Card>
    </div>
  );
}

function ActivityIcon() {
  return <Globe size={19} />;
}


/* ============ مدیریت پورت‌های ورودی Traccar (ادمین) ============ */

function TraccarPortManager() {
  const CAPTURE_TEST_PORT = 1256;
  const [port, setPort] = useState('9026');
  const [models, setModels] = useState([]);
  const [modelSearch, setModelSearch] = useState('');
  const [modelId, setModelId] = useState('');
  const [modelsLoading, setModelsLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [logs, setLogs] = useState([
    'آماده؛ آزمون API مستقل است؛ برای پیکربندی پورت، مدل دستگاه را انتخاب کنید.',
  ]);
  const [error, setError] = useState('');
  const [captureRunning, setCaptureRunning] = useState(false);
  const [captureStreaming, setCaptureStreaming] = useState(false);
  const [captureRemainingSeconds, setCaptureRemainingSeconds] = useState(0);
  const [copyFeedback, setCopyFeedback] = useState('');
  const captureAbortRef = useRef(null);

  useEffect(() => {
    let active = true;
    fetchAllPages(deviceModelsAPI.list)
      .then((items) => {
        if (active) setModels(items);
      })
      .catch((requestError) => {
        if (active) setError(requestError.response?.data?.detail || 'دریافت فهرست مدل‌های دستگاه ناموفق بود.');
      })
      .finally(() => { if (active) setModelsLoading(false); });
    return () => { active = false; };
  }, []);

  const matchingModels = models.filter((model) => {
    const label = `${model.manufacturer || ''} ${model.name || ''} ${model.code || ''}`.toLowerCase();
    return label.includes(modelSearch.trim().toLowerCase());
  }).slice(0, 100);

  const runOperation = async (action, requestedPort = port) => {
    const isApiTest = action === 'api-test';
    const parsedPort = Number(requestedPort);
    if (!isApiTest && (!Number.isInteger(parsedPort) || parsedPort < 1024 || parsedPort > 65535)) {
      setError('شماره پورت باید عدد صحیح بین ۱۰۲۴ و ۶۵۵۳۵ باشد.');
      return { success: false, lines: [] };
    }
    if (action === 'apply' && !modelId) {
      setError('برای پیکربندی خودکار Traccar، مدل دستگاه را انتخاب کنید.');
      return { success: false, lines: [] };
    }
    setBusy(true);
    setError('');
    setLogs((previous) => [...previous, isApiTest ? '> شروع آزمون اتصال API ترکار…' : '> شروع عملیات ' + action + ' برای پورت ' + parsedPort + '…']);
    let operationSucceeded = true;
    const operationLines = [];
    try {
      const token = getAuthToken();
      const response = await fetch(apiClient.defaults.baseURL + '/gps-monitor/ports/', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream', ...(token ? { Authorization: 'Bearer ' + token } : {}) },
        body: JSON.stringify({ action, ...(!isApiTest ? { port: parsedPort } : {}), ...(action === 'apply' ? { device_model_id: Number(modelId) } : {}) }),
      });
      if (!response.ok) {
        let detail = 'درخواست با خطای HTTP ' + response.status + ' مواجه شد.';
        try { const body = await response.json(); detail = body.detail || detail; } catch { /* پاسخ خطا ممکن است JSON نباشد. */ }
        throw new Error(detail);
      }
      if (!response.body) throw new Error('مرورگر امکان دریافت جریان زنده لاگ را فراهم نکرد.');
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      while (true) {
        const { value, done } = await reader.read();
        buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
        const events = buffer.split('\n\n');
        buffer = events.pop() || '';
        for (const event of events) {
          const dataLine = event.split('\n').find((line) => line.startsWith('data: '));
          if (!dataLine) continue;
          try {
            const item = JSON.parse(dataLine.slice(6));
            const line = String(item.line || '');
            operationLines.push(line);
            if (line.startsWith('خطا:') || line.includes('عملیات ناموفق بود')) operationSucceeded = false;
            setLogs((previous) => [...previous, line]);
          } catch {
            operationLines.push(dataLine.slice(6));
            setLogs((previous) => [...previous, dataLine.slice(6)]);
          }
        }
        if (done) break;
      }
    } catch (requestError) {
      operationSucceeded = false;
      operationLines.push('خطا: ' + (requestError.message || 'ارتباط با سرور برقرار نشد.'));
      setError(requestError.message || 'اجرای عملیات ناموفق بود.');
      setLogs((previous) => [...previous, 'خطا: ' + (requestError.message || 'ارتباط با سرور برقرار نشد.')]);
    } finally { setBusy(false); }
    return { success: operationSucceeded, lines: operationLines };
  };

  useEffect(() => {
    let active = true;
    let controller;
    let statusPoll;
    (async () => {
      try {
        const token = getAuthToken();
        const statusResponse = await fetch(apiClient.defaults.baseURL + '/gps-monitor/ports/', {
          method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream', ...(token ? { Authorization: 'Bearer ' + token } : {}) },
          body: JSON.stringify({ action: 'capture-status', port: CAPTURE_TEST_PORT }),
        });
        if (!statusResponse.ok || !statusResponse.body) return;
        const statusText = await statusResponse.text();
        const isRunning = statusText.includes('فعال است');
        const remainingMatch = statusText.match(/زمان باقی‌مانده:\s*(\d+)\s*ثانیه/);
        if (!active || !isRunning) return;
        setCaptureRemainingSeconds(remainingMatch ? Number(remainingMatch[1]) : 0);
        setCaptureRunning(true); setCaptureStreaming(true);
        setLogs((previous) => [...previous, 'شنود قبلی روی سرور فعال است؛ در حال بازیابی لاگ ذخیره‌شده و زنده…']);
        statusPoll = window.setInterval(async () => {
          try {
            const check = await fetch(apiClient.defaults.baseURL + '/gps-monitor/ports/', {
              method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream', ...(token ? { Authorization: 'Bearer ' + token } : {}) },
              body: JSON.stringify({ action: 'capture-status', port: CAPTURE_TEST_PORT }),
            });
            const status = await check.text();
            const remaining = status.match(/زمان باقی‌مانده:\s*(\d+)\s*ثانیه/);
            if (!status.includes('فعال است')) {
              controller?.abort(); setCaptureRunning(false); setCaptureStreaming(false);
              setCaptureRemainingSeconds(0);
              setLogs((previous) => [...previous, 'مهلت شنود پایان یافته یا دریافت متوقف شده است.']);
              window.clearInterval(statusPoll);
            } else if (remaining) {
              setCaptureRemainingSeconds(Number(remaining[1]));
            }
          } catch { /* retry on the next poll */ }
        }, 10000);
        controller = new AbortController();
        const logResponse = await fetch(apiClient.defaults.baseURL + '/gps-monitor/ports/capture/' + CAPTURE_TEST_PORT + '/', {
          headers: { Accept: 'text/event-stream', ...(token ? { Authorization: 'Bearer ' + token } : {}) }, signal: controller.signal,
        });
        if (!logResponse.ok || !logResponse.body) throw new Error('خواندن لاگ شنود ناموفق بود.');
        const reader = logResponse.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';

        while (active) {
          const { value, done } = await reader.read();

          buffer += decoder.decode(value || new Uint8Array(), {
            stream: !done,
          });

          const events = buffer.split('\n\n');
          buffer = events.pop() || '';

          for (const event of events) {
            const dataLine = event
              .split('\n')
              .find((item) => item.startsWith('data: '));

            if (!dataLine) continue;

            try {
              const item = JSON.parse(dataLine.slice(6));

              if (typeof item.line === 'string') {
                setLogs((previous) => [...previous, item.line]);
              }
            } catch {
              setLogs((previous) => [
                ...previous,
                dataLine.slice(6),
              ]);
            }
          }

          if (done) break;
        }
      } catch (err) { if (active && err.name !== 'AbortError') setLogs((previous) => [...previous, 'بازیابی لاگ: ' + err.message]); }
      finally { if (active) setCaptureStreaming(false); }
    })();
    return () => { active = false; controller?.abort(); if (statusPoll) window.clearInterval(statusPoll); };
  }, []);

  const hasCaptureTimeRemaining = captureRemainingSeconds > 0;

  useEffect(() => {
    if (!captureRunning || !hasCaptureTimeRemaining) return undefined;
    const timer = window.setInterval(() => {
      setCaptureRemainingSeconds((value) => Math.max(0, value - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [captureRunning, hasCaptureTimeRemaining]);

  const formatCaptureTime = (seconds) => {
    const safeSeconds = Math.max(0, Number(seconds) || 0);
    const hours = Math.floor(safeSeconds / 3600);
    const minutes = Math.floor((safeSeconds % 3600) / 60);
    const remainder = safeSeconds % 60;
    return [hours, minutes, remainder].map((value) => String(value).padStart(2, '0')).join(':');
  };

  const copyLogs = async () => {
    const content = logs.join('\n');
    if (!content) return;
    try {
      await navigator.clipboard.writeText(content);
      setCopyFeedback('متن لاگ کپی شد');
    } catch {
      setCopyFeedback('کپی خودکار در این مرورگر مجاز نیست؛ از انتخاب و کپی متن استفاده کنید.');
    }
    window.setTimeout(() => setCopyFeedback(''), 3000);
  };

  const toggleCapture = async () => {
    const result = await runOperation('capture-toggle', CAPTURE_TEST_PORT);
    if (!result || !result.success) return;
    const started = result.lines.some((line) => line.includes('شروع شد'));
    const stopped = result.lines.some((line) => line.includes('متوقف شد') || line.includes('فعال نیست'));
    if (started) {
      setCaptureRunning(true);
      setCaptureRemainingSeconds(6 * 60 * 60);
      setCaptureStreaming(true);
      const controller = new AbortController();
      captureAbortRef.current = controller;
      try {
        const token = getAuthToken();
        const response = await fetch(apiClient.defaults.baseURL + '/gps-monitor/ports/capture/' + CAPTURE_TEST_PORT + '/', {
          headers: { Accept: 'text/event-stream', ...(token ? { Authorization: 'Bearer ' + token } : {}) },
          signal: controller.signal,
        });
        if (!response.ok || !response.body) throw new Error('دریافت لاگ زنده ناموفق بود (HTTP ' + response.status + ').');
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        while (true) {
          const { value, done } = await reader.read();
          buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
          const events = buffer.split('\n\n');
          buffer = events.pop() || '';
          for (const event of events) {
            const dataLine = event.split('\n').find((line) => line.startsWith('data: '));
            if (!dataLine) continue;
            try { const item = JSON.parse(dataLine.slice(6)); setLogs((previous) => [...previous, item.line]); }
            catch { setLogs((previous) => [...previous, dataLine.slice(6)]); }
          }
          if (done) break;
        }
      } catch (streamError) {
        if (streamError.name !== 'AbortError') setLogs((previous) => [...previous, 'خطای دریافت لاگ: ' + streamError.message]);
      } finally {
        setCaptureStreaming(false);
        captureAbortRef.current = null;
        if (!controller.signal.aborted) {
          try {
            const statusToken = getAuthToken();
            const statusResponse = await fetch(apiClient.defaults.baseURL + '/gps-monitor/ports/', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream', ...(statusToken ? { Authorization: 'Bearer ' + statusToken } : {}) },
              body: JSON.stringify({ action: 'capture-status', port: CAPTURE_TEST_PORT }),
            });
            const statusText = await statusResponse.text();
            if (statusResponse.ok && (
              statusText.includes('شنود آزمایشی پورت 1256 فعال نیست')
              || statusText.includes('فایل وضعیت قدیمی است')
            )) {
              setCaptureRunning(false);
              setCaptureRemainingSeconds(0);
            }
          } catch {
            // Keep the last known capture state if the status check is unavailable.
          }
        }
      }
    } else if (stopped) {
      captureAbortRef.current?.abort();
      captureAbortRef.current = null;
      setCaptureRunning(false);
      setCaptureRemainingSeconds(0);
      setCaptureStreaming(false);
    }
  };

  return (
    <Card title="مدیریت پورت‌های ورودی GPS" subtitle="پیکربندی شنونده Traccar، تنظیم فایروال و بررسی دریافت ترافیک ورودی">
      <div className="space-y-5">
        {error && <div role="alert" className="rounded-field border border-danger/30 bg-danger/10 px-4 py-3 text-sm text-danger">{error}</div>}
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div>
            <label htmlFor="traccar-input-port" className="mb-2 block text-sm text-text-secondary">شماره پورت</label>
            <input
              id="traccar-input-port"
              type="number"
              min="1024"
              max="65535"
              step="1"
              value={port}
              disabled={busy || captureRunning}
              onChange={(event) => setPort(event.target.value)}
              className="w-full rounded-field border border-border-base bg-bg-elevated px-4 py-3 text-sm text-text-primary outline-none focus:border-brand-500 disabled:opacity-60"
              placeholder="مثلاً 9026"
            />
            <p className="mt-2 text-xs leading-6 text-text-muted">این شماره باید با پورت تنظیم‌شده روی دستگاه و فورواردشده توسط ISP مطابقت داشته باشد.</p>
          </div>
          <div>
            <label htmlFor="traccar-device-model-search" className="mb-2 block text-sm text-text-secondary">مدل دستگاه برای تنظیم خودکار Traccar</label>
            <input
              id="traccar-device-model-search"
              type="search"
              value={modelSearch}
              disabled={busy || captureRunning || modelsLoading}
              onChange={(event) => setModelSearch(event.target.value)}
              className="mb-2 w-full rounded-field border border-border-base bg-bg-elevated px-4 py-3 text-sm text-text-primary outline-none focus:border-brand-500 disabled:opacity-60"
              placeholder="جست‌وجوی سازنده یا مدل…"
            />
            <select
              aria-label="مدل دستگاه"
              value={modelId}
              disabled={busy || captureRunning || modelsLoading}
              onChange={(event) => setModelId(event.target.value)}
              className="w-full rounded-field border border-border-base bg-bg-elevated px-4 py-3 text-sm text-text-primary outline-none focus:border-brand-500 disabled:opacity-60"
            >
              <option value="">{modelsLoading ? 'در حال دریافت مدل‌ها…' : 'انتخاب مدل دستگاه'}</option>
              {matchingModels.map((model) => (
                <option key={model.id} value={model.id}>{model.manufacturer} — {model.name}</option>
              ))}
            </select>
            <p className="mt-2 text-xs leading-6 text-text-muted">پروتکل در رابط کاربری نمایش داده یا انتخاب نمی‌شود؛ تنظیم داخلی از کاتالوگ مدل انتخاب‌شده استخراج می‌شود.</p>
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          <Button variant="secondary" disabled={busy || captureRunning} onClick={() => runOperation('api-test')}>آزمون اتصال API ترکار</Button>
          <Button variant={captureRunning ? 'danger' : 'primary'} disabled={busy} onClick={() => { void toggleCapture(); }}>{captureRunning ? 'توقف رصد زنده پورت ۱۲۵۶' : 'دریافت دیتای تست پورت ۱۲۵۶ (ثابت)'}</Button>
          <Button disabled={busy || captureRunning || modelsLoading || !modelId} onClick={() => runOperation('apply')}>
            {busy ? 'در حال اجرا…' : 'پیکربندی فایروال و Traccar'}
          </Button>
          <Button variant="secondary" disabled={busy || captureRunning} onClick={() => runOperation('status')}>بررسی شنونده پورت</Button>
          <Button variant="secondary" disabled={busy || captureRunning} onClick={() => runOperation('diagnostics')}>گزارش وضعیت و خطاهای Traccar</Button>
          <Button
            variant="secondary"
            disabled={busy || captureRunning}
            onClick={() => {
              if (!window.confirm('مالکیت و مجوز خواندن فایل تنظیمات فقط برای کاربر سرویس Traccar اصلاح و سرویس دوباره راه‌اندازی می‌شود. هیچ قانون فایروالی تغییر نمی‌کند. ادامه می‌دهید؟')) return;
              return runOperation('repair-permissions');
            }}
          >ترمیم دسترسی فایل تنظیمات Traccar</Button>
          <Button
            variant="secondary"
            disabled={busy}
            onClick={() => {
              if (!window.confirm('آخرین نسخه پشتیبان traccar.xml بازیابی و مجوز دسترسی سرویس نیز اصلاح می‌شود؛ سپس Traccar راه‌اندازی مجدد می‌شود. هیچ قانون فایروالی تغییر نمی‌کند. ادامه می‌دهید؟')) return;
              return runOperation('restore');
            }}
          >بازیابی آخرین نسخه پشتیبان</Button>
          <Button variant="secondary" disabled={busy || captureRunning} onClick={() => runOperation('test')}>آزمون ترافیک ورودی (۲۰ ثانیه)</Button>
          <Button variant="secondary" disabled={busy} onClick={() => setLogs([])}>پاک‌کردن خروجی</Button>
        </div>

        <div className="overflow-hidden rounded-field border border-border-base bg-bg-base">
          <div className="flex items-center justify-between border-b border-border-base px-4 py-2">
            <div className="flex items-center gap-3">
              <span className="text-xs font-medium text-text-primary">گزارش اجرای عملیات</span>
              <button type="button" title="کپی تمام لاگ‌ها" aria-label="کپی تمام لاگ‌ها" disabled={!logs.length} onClick={copyLogs} className="inline-flex h-8 w-8 items-center justify-center rounded-field border border-border-base text-text-secondary transition-colors hover:bg-bg-hover hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-40"><Copy size={15} aria-hidden="true" /></button>
            </div>
            <div className="flex items-center gap-3 text-[10px] text-text-muted">
              {captureRunning && <span dir="ltr" className="font-mono">{formatCaptureTime(captureRemainingSeconds)}</span>}
              <span>{captureStreaming ? 'رصد زنده فعال' : busy ? 'در حال اجرا' : captureRunning ? 'شنود فعال' : 'آماده'}</span>
            </div>
          </div>
          {copyFeedback && <div role="status" className="border-b border-border-base px-4 py-1 text-[10px] text-text-secondary">{copyFeedback}</div>}
          <pre
            role="log"
            aria-live="polite"
            className="max-h-80 min-h-36 overflow-auto whitespace-pre-wrap break-words p-4 font-mono text-xs leading-6 text-emerald-300"
          >{logs.length ? logs.join('\n') : 'خروجی خالی است.'}</pre>
        </div>
        <p className="text-xs leading-6 text-text-muted">
          برای شناسایی پروتکل ناشناخته، پورت ثابت ۱۲۵۶ مخصوص شنود آزمایشی است و از شماره پورت بالای این بخش مستقل عمل می‌کند. ابتدا فوروارد ورودی TCP و UDP پورت ۱۲۵۶ را در روتر/رادیو برقرار کنید؛ UFW سرور هنگام شروع شنود باز می‌شود. سپس دستگاه را موقتاً به پورت ۱۲۵۶ بفرستید و «دریافت دیتای تست پورت ۱۲۵۶» را بزنید. داده خام به‌صورت HEX ثبت می‌شود و وارد جداول GPS سانا نمی‌شود. هنگام ضبط، Traccar نباید روی ۱۲۵۶ شنونده داشته باشد. پس از دریافت نمونه، شنود را متوقف کنید. با توقف شنود، فقط قانون‌های موقت UFW که این ابزار ایجاد کرده است حذف می‌شوند؛ فوروارد TCP/UDP پورت ۱۲۵۶ در روتر باید دائماً فعال بماند تا برای آزمایش دستگاه‌های بعدی نیز آماده باشد. سپس پروتکل را از روی داده خام شناسایی کنید و دستگاه را به پورت واقعی و فعال همان پروتکل در Traccar تنظیم کنید؛ پورت ۱۲۵۶ هرگز نباید در تنظیمات Traccar وارد یا به آن اختصاص داده شود. سقف فایل ضبط ۴ مگابایت است.
        </p>
      </div>
    </Card>
  );
}

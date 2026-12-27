import { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Building2, User as UserIcon, FileText, Package, CreditCard, CheckCircle2,
  ArrowLeft, ArrowRight, Check, AlertCircle, Hash, Phone, Plus, Trash2,
} from 'lucide-react';
import PageHeader from '../components/PageHeader';
import Card from '../components/Card';
import Modal from '../components/Modal';
import Button from '../components/Button';
import Input from '../components/Input';
import Select from '../components/Select';
import Badge from '../components/Badge';
import LoadingSpinner from '../components/LoadingSpinner';
import AddDeviceModal from '../components/AddDeviceModal';
import { useApi } from '../hooks/useApi';
import { devicesAPI } from '../api/services/fleet';
import { subscriptionsAPI } from '../api/services/subscriptions';
import { organizationsAPI } from '../api/services/organizations';
import JalaliDatePicker from '../components/JalaliDatePicker';
import { toJalali, todayGregorian } from '../utils/dateUtils';
import UserComboBox from '../components/UserComboBox';
import { fetchAllPages } from '../utils/fetchAllPages';
import { getApiErrorMessages } from '../utils/apiErrorMessage.js';


const STEPS = [
  { id: 1, title: 'نوع مشتری',      icon: UserIcon },
  { id: 2, title: 'اطلاعات مشتری',  icon: Building2 },
  { id: 3, title: 'اطلاعات قرارداد', icon: FileText },
  { id: 4, title: 'دستگاه‌ها',       icon: Package },
  { id: 5, title: 'پرداخت',         icon: CreditCard },
  { id: 6, title: 'خلاصه',          icon: CheckCircle2 },
];

export default function SubscriptionWizard() {
  const navigate = useNavigate();
  const [step, setStep] = useState(1);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [usernameAvailability, setUsernameAvailability] = useState('idle');
  const [pendingCustomerType, setPendingCustomerType] = useState(null);

  const [form, setForm] = useState({
    customer_type: 'organization',
    organization_id: null,
    organization_selection_touched: false,
    organization_list_error: '',
    organization_list_loading: false,
    organization_name: '',
    organization_code: '',
    registration_number: '',
    economy_code: '',
    organization_phone: '',
    organization_email: '',
    organization_address: '',
    username: '',
    password: '',
    first_name: '',
    last_name: '',
    mobile: '',
    national_id: '',
    address: '',
    contract_number: '',
    existing_user_id: null,
    start_date: '',
    end_date: '',
    price: '',
    notes: '',
    devices: [],
    payments: [],
    installment_plan: {
      enabled: false,
      saved: false,
      interval_months: 3,
      installment_count: 4,
      calculation_mode: 'equal',
      surplus_policy: 'credit',
      custom_amounts_text: '',
    },
  });

  // تولید شماره قرارداد خودکار از Backend
  useEffect(() => {
    let cancelled = false;
    const customerType = form.customer_type;

    const fetchNextNumber = async () => {
      try {
        const data = await subscriptionsAPI.getNextNumber(customerType);
        if (cancelled) return;

        setForm((current) => (
          current.customer_type === customerType
            ? { ...current, contract_number: data.contract_number }
            : current
        ));
      } catch (err) {
        if (cancelled) return;

        console.error('Error fetching contract number:', err);
        setForm((current) => (
          current.customer_type === customerType
            ? { ...current, contract_number: '' }
            : current
        ));
        setError('دریافت شماره قرارداد از سرور ناموفق بود؛ لطفاً دوباره تلاش کنید.');
      }
    };

    fetchNextNumber();

    return () => {
      cancelled = true;
    };
  }, [form.customer_type]);
  const updateForm = (key, value) => {
    setForm((f) => {
      if (key === 'start_date' || key === 'end_date') {
        const next = { ...f, [key]: value };
        if (key === 'start_date' && next.end_date && value && value > next.end_date) {
          next.end_date = '';
        }
        next.devices = f.devices.map((device) => (
          (device.start_date === f.start_date && device.end_date === f.end_date)
            ? { ...device, start_date: next.start_date, end_date: next.end_date }
            : device
        ));
        return next;
      }
      return { ...f, [key]: value };
    });
  };

  const requestCustomerTypeChange = (nextType) => {
    if (nextType === form.customer_type) return;

    const hasCustomerData = Boolean(
      form.organization_id || form.organization_name || form.organization_code
      || form.registration_number || form.economy_code || form.organization_phone
      || form.organization_email || form.organization_address || form.existing_user_id
      || form.username || form.password || form.first_name || form.last_name
      || form.mobile || form.national_id || form.address
    );

    if (hasCustomerData) {
      setPendingCustomerType(nextType);
      return;
    }

    applyCustomerTypeChange(nextType);
  };

  const applyCustomerTypeChange = (nextType) => {
    setForm((current) => ({
      ...current,
      customer_type: nextType,
      contract_number: '',
      organization_id: null,
      organization_selection_touched: false,
      organization_list_error: '',
      organization_list_loading: false,
      organization_name: '',
      organization_code: '',
      registration_number: '',
      economy_code: '',
      organization_phone: '',
      organization_email: '',
      organization_address: '',
      existing_user_id: null,
      username: '',
      password: '',
      first_name: '',
      last_name: '',
      mobile: '',
      national_id: '',
      address: '',
    }));
    setUsernameAvailability('idle');
    setPendingCustomerType(null);
    setError('');
  };

  const validateStep = () => {
    setError('');

    if (step === 1) {
      if (!form.customer_type) {
        setError('نوع مشتری را انتخاب کنید');
        return false;
      }
    }

    if (step === 2) {
      if (form.customer_type === 'organization') {
        if (form.organization_list_loading) {
          setError('لطفاً تا پایان دریافت فهرست شرکت‌ها صبر کنید');
          return false;
        }
        if (form.organization_list_error) {
          setError('دریافت فهرست شرکت‌ها ناموفق بود؛ برای جلوگیری از ثبت شرکت تکراری، ابتدا دوباره تلاش کنید');
          return false;
        }
        if (!form.organization_name.trim()) {
          setError('نام سازمان الزامی است');
          return false;
        }
      }
      if (!form.username.trim()) {
        setError('نام کاربری الزامی است');
        return false;
      }
      if (!form.existing_user_id && usernameAvailability === 'taken') {
        setError('این نام کاربری قبلاً در سامانه استفاده شده است؛ نام دیگری انتخاب کنید');
        return false;
      }
      if (!form.existing_user_id && usernameAvailability === 'checking') {
        setError('لطفاً تا پایان بررسی سراسری نام کاربری صبر کنید');
        return false;
      }
      if (!form.existing_user_id && usernameAvailability === 'error') {
        setError('بررسی یکتایی نام کاربری به دلیل خطای ارتباط با سرور انجام نشد؛ دوباره تلاش کنید');
        return false;
      }
      if (!form.existing_user_id && (!form.password || form.password.length < 8)) {
        setError('رمز عبور باید حداقل ۸ کاراکتر باشد');
        return false;
      }
      if (!form.first_name || !form.last_name) {
        setError('نام و نام خانوادگی الزامی است');
        return false;
      }
      if (!form.mobile) {
        setError('موبایل الزامی است');
        return false;
      }
    }

    if (step === 3) {
      if (!form.contract_number) {
        setError('شماره قرارداد الزامی است');
        return false;
      }
      if (!form.start_date) {
        setError('تاریخ شروع الزامی است');
        return false;
      }
      if (!form.end_date) {
        setError('تاریخ پایان الزامی است');
        return false;
      }
      if (form.start_date > form.end_date) {
        setError('تاریخ پایان باید بعد از تاریخ شروع باشد');
        return false;
      }
      if (parseAmountInput(form.price) <= 0) {
        setError('مبلغ کل قرارداد باید بیشتر از صفر باشد');
        return false;
      }
    }

    if (step === 5 && form.installment_plan?.enabled) {
      const plan = form.installment_plan;
      if (!plan.saved) {
        setError('ابتدا با زدن دکمه «ثبت اقساط»، برنامه اقساط را ثبت کنید');
        return false;
      }
      const scheduled = parseAmountInput(form.price) - form.payments.reduce((sum, item) => sum + Number(item.amount || 0), 0);
      if (scheduled <= 0) {
        setError('پس از کسر دریافتی اولیه، مبلغی برای تقسیط باقی نمانده است');
        return false;
      }
      if (!Number.isInteger(Number(plan.installment_count)) || Number(plan.installment_count) < 1 || Number(plan.installment_count) > 120) {
        setError('تعداد اقساط باید بین ۱ تا ۱۲۰ باشد');
        return false;
      }
      if (!Number.isInteger(Number(plan.interval_months)) || Number(plan.interval_months) < 1 || Number(plan.interval_months) > 120) {
        setError('فاصله اقساط باید بین ۱ تا ۱۲۰ ماه باشد');
        return false;
      }
      if (plan.calculation_mode === 'custom') {
        const amounts = String(plan.custom_amounts_text || '').split(/[؛;\n]/).map((value) => parseAmountInput(value.trim()));
        if (amounts.length !== Number(plan.installment_count) || amounts.some((value) => value <= 0) || amounts.reduce((sum, value) => sum + value, 0) !== scheduled) {
          setError('مبالغ دلخواه اقساط باید به تعداد اقساط وارد شوند و مجموعشان دقیقاً برابر مبلغ قابل تقسیط باشد');
          return false;
        }
      }
    }

    if (step === 4) {
      if (!Array.isArray(form.devices) || form.devices.length === 0) {
        setError('حداقل یک دستگاه انتخاب کنید');
        return false;
      }
      for (let index = 0; index < form.devices.length; index += 1) {
        const device = form.devices[index];
        if (!device.start_date || !device.end_date) {
          setError(`تاریخ شروع و پایان دستگاه ${index + 1} را مشخص کنید`);
          return false;
        }
        if (device.start_date > device.end_date) {
          setError(`تاریخ پایان دستگاه ${index + 1} باید بعد از تاریخ شروع باشد`);
          return false;
        }
        if (
          device.start_date < form.start_date
          || device.end_date > form.end_date
        ) {
          setError(`بازه زمانی دستگاه ${index + 1} باید داخل بازه قرارداد باشد`);
          return false;
        }
      }
    }

    return true;
  };

  const nextStep = () => {
    if (validateStep()) {
      setStep((s) => Math.min(s + 1, 6));
    }
  };

  const prevStep = () => {
    setError('');
    setStep((s) => Math.max(s - 1, 1));
  };

  const handleSubmit = async () => {
    if (!Array.isArray(form.devices) || form.devices.length === 0) {
      setStep(4);
      setError('برای ثبت قرارداد، حداقل یک دستگاه انتخاب کنید');
      return;
    }
    setSaving(true);
    setError('');

    try {
      const payload = {
        customer_type: form.customer_type,
        ...(form.customer_type === 'organization' ? {
          organization_id: form.organization_id || null,
          organization_name: form.organization_name,
          organization_code: form.organization_code,
          registration_number: form.registration_number,
          economy_code: form.economy_code,
          organization_phone: form.organization_phone,
          organization_email: form.organization_email,
          organization_address: form.organization_address,
        } : {}),
        username: form.username,
        // Existing accounts do not need a password. Omitting the field is
        // important because the API CharField rejects an explicitly blank value.
        ...(!form.existing_user_id ? { password: form.password } : {}),
        first_name: form.first_name,
        last_name: form.last_name,
        mobile: form.mobile,
        national_id: form.national_id,
        address: form.address,
        existing_user_id: form.existing_user_id || null,
        contract_number: form.contract_number,
        start_date: form.start_date,
        end_date: form.end_date,
        price: parseAmountInput(form.price),
        notes: form.notes,
        devices: form.devices,
        payments: form.payments,
        installment_plan: form.installment_plan?.enabled && form.installment_plan?.saved ? {
          interval_months: Number(form.installment_plan.interval_months),
          installment_count: Number(form.installment_plan.installment_count),
          calculation_mode: form.installment_plan.calculation_mode,
          surplus_policy: form.installment_plan.surplus_policy,
          custom_amounts: form.installment_plan.calculation_mode === 'custom'
            ? String(form.installment_plan.custom_amounts_text || '').split(/[؛;\n]/).map((value) => parseAmountInput(value.trim()))
            : [],
        } : null,
      };

      const result = await subscriptionsAPI.create(payload);
      navigate(`/panel/subscriptions/${result.id}`);
    } catch (err) {
      console.error('Error creating subscription:', err);
      setError(getApiErrorMessages(err).join('\n'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-6">

      <PageHeader
        title="افزودن قرارداد جدید"
        subtitle="اطلاعات را در ۶ مرحله وارد کنید"
        actions={
          <Button variant="secondary" onClick={() => navigate('/panel/subscriptions')}>
            انصراف
          </Button>
        }
      />

      <Card>
        <div className="grid min-w-0 grid-cols-6 items-start gap-1">
          {STEPS.map((s, idx) => {
            const Icon = s.icon;
            const isActive = step === s.id;
            const isDone = step > s.id;
            return (
              <div key={s.id} className="flex min-w-0 items-center">
                <div className="flex min-w-0 flex-1 flex-col items-center gap-2">
                  <div
                    className={`w-10 h-10 rounded-full flex items-center justify-center transition-all
                      ${isDone ? 'bg-success text-bg-base' : ''}
                      ${isActive ? 'bg-brand-500 text-bg-base' : ''}
                      ${!isActive && !isDone ? 'bg-bg-base border border-border-base text-text-muted' : ''}
                    `}
                  >
                    {isDone ? <Check size={18} /> : <Icon size={18} />}
                  </div>
                  <span className={`min-w-0 break-words px-0.5 text-center text-[10px] leading-4 ${isActive ? 'text-text-primary font-medium' : 'text-text-muted'}`}>
                    {s.title}
                  </span>
                </div>
                {idx < STEPS.length - 1 && (
                  <div className={`h-px min-w-0 flex-1 mx-0.5 mb-5 ${step > s.id ? 'bg-success' : 'bg-border-base'}`} />
                )}
              </div>
            );
          })}
        </div>
      </Card>

      {error && (
        <div className="bg-danger/10 border border-danger/30 rounded-field p-4 flex items-start gap-3">
          <AlertCircle size={18} className="text-danger flex-shrink-0 mt-0.5" />
          <p className="text-sm text-danger whitespace-pre-line">{error}</p>
        </div>
      )}

      <Card>
        {step === 1 && <Step1 form={form} onRequestCustomerTypeChange={requestCustomerTypeChange} />}
        {step === 2 && (
          <Step2
            form={form}
            updateForm={updateForm}
            setForm={setForm}
            onUsernameAvailabilityChange={setUsernameAvailability}
          />
        )}
        {step === 3 && <Step3 form={form} updateForm={updateForm} />}
        {step === 4 && <Step4 form={form} updateForm={updateForm} />}
        {step === 5 && <Step5 form={form} updateForm={updateForm} setError={setError} />}
        {step === 6 && <Step6 form={form} />}
      </Card>

      <div className="flex items-center justify-between">
        <Button
          variant="secondary"
          onClick={prevStep}
          disabled={step === 1}
          icon={ArrowRight}
        >
          مرحله قبل
        </Button>

        {step < 6 ? (
          <Button key="wizard-next-step" onClick={nextStep} icon={ArrowLeft}>
            مرحله بعد
          </Button>
        ) : (
          <Button
            key="wizard-submit-contract"
            onClick={handleSubmit}
            disabled={saving}
            icon={Check}
          >
            {saving ? 'در حال ثبت...' : 'ثبت قرارداد'}
          </Button>
        )}
      </div>

      <Modal
        open={Boolean(pendingCustomerType)}
        onClose={() => setPendingCustomerType(null)}
        title="تغییر نوع مشتری"
        footer={
          <>
            <Button variant="secondary" onClick={() => setPendingCustomerType(null)}>
              انصراف
            </Button>
            <Button onClick={() => applyCustomerTypeChange(pendingCustomerType)}>
              تأیید و پاک‌سازی اطلاعات مشتری
            </Button>
          </>
        }
      >
        <p className="text-sm text-text-secondary leading-7">
          با تغییر نوع مشتری، اطلاعات سازمان، مدیر/کاربر و مشخصات مشتری فعلی پاک می‌شوند
          و باید اطلاعات مشتری جدید را وارد کنید.
        </p>
        <p className="text-sm text-text-primary mt-3 leading-7">
          اطلاعات قرارداد، تاریخ‌ها، دستگاه‌های انتخاب‌شده و پرداخت‌ها حفظ خواهند شد.
        </p>
      </Modal>
    </div>
  );
}

/* ═══════════════════════════════════════════════
   مرحله ۱ — نوع مشتری
   ═══════════════════════════════════════════════ */

function Step1({ form, onRequestCustomerTypeChange }) {
  return (
    <div className="space-y-6">
      <div>
        <h3 className="text-lg font-semibold text-text-primary mb-1">نوع مشتری</h3>
        <p className="text-sm text-text-muted">مشخص کنید قرارداد برای شخص حقیقی است یا شرکت/سازمان</p>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <button
          type="button"
          onClick={() => onRequestCustomerTypeChange('organization')}
          className={`p-6 rounded-card border-2 text-right transition-all
            ${form.customer_type === 'organization'
              ? 'border-brand-500 bg-brand-500/5'
              : 'border-border-base hover:border-border-strong'
            }`}
        >
          <div className="flex items-start gap-4">
            <div className={`w-12 h-12 rounded-field flex items-center justify-center flex-shrink-0 theme-icon-surface
              ${form.customer_type === 'organization' ? 'bg-brand-500/20' : 'bg-bg-hover'}`}>
              <Building2 size={24} className={form.customer_type === 'organization' ? 'text-brand-400' : 'text-text-muted'} />
            </div>
            <div className="flex-1">
              <h4 className="text-base font-semibold text-text-primary mb-1">سازمانی</h4>
              <p className="text-xs text-text-muted leading-relaxed">
                شرکت، سازمان یا مجموعه‌ای که می‌تواند شعبه، کاربر و ناوگان داشته باشد
              </p>
            </div>
          </div>
        </button>

        <button
          type="button"
          onClick={() => onRequestCustomerTypeChange('personal')}
          className={`p-6 rounded-card border-2 text-right transition-all
            ${form.customer_type === 'personal'
              ? 'border-info bg-info/5'
              : 'border-border-base hover:border-border-strong'
            }`}
        >
          <div className="flex items-start gap-4">
            <div className={`w-12 h-12 rounded-field flex items-center justify-center flex-shrink-0 theme-icon-surface
              ${form.customer_type === 'personal' ? 'bg-info/20' : 'bg-bg-hover'}`}>
              <UserIcon size={24} className={form.customer_type === 'personal' ? 'text-info' : 'text-text-muted'} />
            </div>
            <div className="flex-1">
              <h4 className="text-base font-semibold text-text-primary mb-1">شخصی</h4>
              <p className="text-xs text-text-muted leading-relaxed">
                شخص حقیقی که خودروی شخصی دارد و به مدیریت شعبه یا کاربر نیازی ندارد
              </p>
            </div>
          </div>
        </button>
      </div>
    </div>
  );
}

/* ═══════════════════════════════════════════════
   مرحله ۲ — اطلاعات مشتری
   ═══════════════════════════════════════════════ */

function Step2({ form, updateForm, setForm, onUsernameAvailabilityChange }) {
  const isOrg = form.customer_type === 'organization';
  const [organizations, setOrganizations] = useState([]);
  const [organizationsLoading, setOrganizationsLoading] = useState(false);
  const [organizationsRetry, setOrganizationsRetry] = useState(0);

  useEffect(() => {
    if (!isOrg) {
      setForm((current) => ({ ...current, organization_list_loading: false }));
      return;
    }
    let cancelled = false;
    const loadOrganizations = async () => {
      setOrganizationsLoading(true);
      setForm((current) => ({
        ...current,
        organization_list_error: '',
        organization_list_loading: true,
      }));
      try {
        const list = await fetchAllPages(organizationsAPI.list);
        if (!cancelled) setOrganizations(list);
      } catch (err) {
        console.error('Error loading organizations:', err);
        if (!cancelled) {
          setOrganizations([]);
          setForm((current) => ({
            ...current,
            organization_list_error: 'دریافت فهرست شرکت‌ها ناموفق بود. اتصال به سرور را بررسی و دوباره تلاش کنید.',
          }));
        }
      } finally {
        if (!cancelled) {
          setOrganizationsLoading(false);
          setForm((current) => ({ ...current, organization_list_loading: false }));
        }
      }
    };
    loadOrganizations();
    return () => { cancelled = true; };
  }, [isOrg, organizationsRetry, setForm]);

  const applyOrganization = (organization) => {
    setForm((f) => ({
      ...f,
      organization_id: organization?.id ?? null,
      organization_selection_touched: true,
      organization_name: organization?.name || '',
      organization_code: organization?.code || '',
      registration_number: organization?.registration_number || '',
      economy_code: organization?.economy_code || '',
      organization_phone: organization?.phone || '',
      organization_email: organization?.email || '',
      organization_address: organization?.address || '',
    }));
  };

  return (
    <div className="space-y-6">
      <div>
        <h3 className="text-lg font-semibold text-text-primary mb-1">
          {isOrg ? 'اطلاعات سازمان و کاربر مدیر' : 'اطلاعات مشتری'}
        </h3>
        <p className="text-sm text-text-muted">
          {isOrg
            ? 'سازمان و مدیر شرکت را مستقل از یکدیگر انتخاب کنید'
            : 'اطلاعات شخصی و اطلاعات ورود را وارد کنید'}
        </p>
      </div>

      {isOrg && (
        <div className="space-y-4">
          <h4 className="text-xs font-medium text-text-muted">انتخاب سازمان</h4>
          <div>
            <label className="block text-sm text-text-secondary mb-2">سازمان مشتری</label>
            <select
              value={form.organization_id || 'new'}
              onChange={(e) => {
                if (e.target.value === 'new') {
                  applyOrganization(null);
                  return;
                }
                const selected = organizations.find((org) => String(org.id) === e.target.value);
                if (selected) applyOrganization(selected);
              }}
              disabled={organizationsLoading || Boolean(form.organization_list_error)}
              className="w-full bg-bg-base border border-border-base rounded-field px-3 py-2.5 text-sm text-text-primary focus:outline-none focus:ring-2 focus:ring-brand-500/20"
            >
              <option value="new">ایجاد سازمان جدید</option>
              {organizations.filter((org) => org.status === 'active').map((org) => (
                <option key={org.id} value={org.id}>{org.name} — {org.code}</option>
              ))}
            </select>
            {organizationsLoading && (
              <p className="text-[10px] text-text-muted mt-1">در حال دریافت فهرست سازمان‌ها...</p>
            )}
            {form.organization_list_error && (
              <div role="alert" className="mt-2 rounded-field border border-danger/30 bg-danger/10 p-3 text-xs text-danger">
                <p>{form.organization_list_error}</p>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  className="mt-2"
                  disabled={organizationsLoading}
                  onClick={() => setOrganizationsRetry((value) => value + 1)}
                >
                  تلاش دوباره
                </Button>
              </div>
            )}
          </div>

          <div className="space-y-4">
            <h4 className="text-xs font-medium text-text-muted">
              {form.organization_id ? 'اطلاعات سازمان انتخاب‌شده (فقط نمایش)' : 'اطلاعات سازمان جدید'}
            </h4>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <Input
                label="نام سازمان"
                value={form.organization_name}
                onChange={(e) => updateForm('organization_name', e.target.value)}
                disabled={Boolean(form.organization_id)}
                placeholder="نام کامل شرکت"
                required
              />
              <Input
                label="شماره ثبت"
                value={form.registration_number}
                onChange={(e) => updateForm('registration_number', e.target.value)}
                disabled={Boolean(form.organization_id)}
              />
              <Input
                label="کد اقتصادی"
                value={form.economy_code}
                onChange={(e) => updateForm('economy_code', e.target.value)}
                disabled={Boolean(form.organization_id)}
              />
              <Input
                label="تلفن سازمان"
                icon={Phone}
                value={form.organization_phone}
                onChange={(e) => updateForm('organization_phone', e.target.value)}
                disabled={Boolean(form.organization_id)}
              />
              <Input
                label="ایمیل سازمان"
                value={form.organization_email}
                onChange={(e) => updateForm('organization_email', e.target.value)}
                disabled={Boolean(form.organization_id)}
              />
            </div>
            <Input
              label="آدرس سازمان"
              value={form.organization_address}
              onChange={(e) => updateForm('organization_address', e.target.value)}
              disabled={Boolean(form.organization_id)}
            />
          </div>
        </div>
      )}

      <div className="space-y-4 pt-4 border-t border-border-base">
        <h4 className="text-xs font-medium text-text-muted">
          {isOrg ? 'انتخاب مدیر شرکت' : 'اطلاعات کاربری و اطلاعات ورود'}
        </h4>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <UserComboBox
            label="نام کاربری"
            value={form.username}
            onChange={(val) => updateForm('username', val)}
            selectedUserId={form.existing_user_id}
            accountType={form.customer_type}
            onUsernameAvailabilityChange={onUsernameAvailabilityChange}
            onSelectUser={(user) => {
              setForm((f) => {
                const updates = {
                  ...f,
                  existing_user_id: user.id,
                  username: user.username,
                  first_name: user.first_name || '',
                  last_name: user.last_name || '',
                  mobile: user.mobile || '',
                  national_id: user.national_id || '',
                  address: user.address || '',
                };

                // سازمان مدیر فقط برای پیش‌انتخاب است؛ انتخاب سازمان مستقل و قابل تغییر می‌ماند.
                if (
                  user.account_type === 'organization' &&
                  user.organization_data &&
                  !f.organization_id &&
                  !f.organization_selection_touched
                ) {
                  const org = user.organization_data;
                  updates.organization_id = org.id;
                  updates.organization_name = org.name || '';
                  updates.organization_code = org.code || '';
                  updates.registration_number = org.registration_number || '';
                  updates.economy_code = org.economy_code || '';
                  updates.organization_phone = org.phone || '';
                  updates.organization_email = org.email || '';
                  updates.organization_address = org.address || '';
                }

                return updates;
              });
            }}
            onClearUser={() => {
              setForm((f) => ({
                ...f,
                existing_user_id: null,
                first_name: '',
                last_name: '',
                mobile: '',
                national_id: '',
                address: '',
              }));
            }}
            required
          />

          {!form.existing_user_id && (
            <Input
              type="password"
              label="رمز عبور"
              value={form.password}
              onChange={(e) => updateForm('password', e.target.value)}
              placeholder="حداقل ۸ کاراکتر"
              required
            />
          )}

          {form.existing_user_id && (
            <div className="bg-info/10 border border-info/30 rounded-field p-3 flex items-start gap-2">
              <Check size={16} className="text-info flex-shrink-0 mt-0.5" />
              <p className="text-xs text-text-secondary leading-relaxed">
                کاربر موجود انتخاب شده است. اطلاعات حساب فقط نمایش داده می‌شود و در فرایند ایجاد قرارداد تغییر نمی‌کند.
              </p>
            </div>
          )}

          <Input
            label="نام"
            value={form.first_name}
            onChange={(e) => updateForm('first_name', e.target.value)}
            disabled={Boolean(form.existing_user_id)}
            required
          />
          <Input
            label="نام خانوادگی"
            value={form.last_name}
            onChange={(e) => updateForm('last_name', e.target.value)}
            disabled={Boolean(form.existing_user_id)}
            required
          />
          <Input
            label="موبایل"
            icon={Phone}
            value={form.mobile}
            onChange={(e) => updateForm('mobile', e.target.value)}
            disabled={Boolean(form.existing_user_id)}
            placeholder="۰۹xxxxxxxxx"
            required
          />
          <Input
            label="کد ملی"
            value={form.national_id}
            onChange={(e) => updateForm('national_id', e.target.value)}
            disabled={Boolean(form.existing_user_id)}
            placeholder="۱۰ رقم"
          />

          {!isOrg && (
            <Input
              label="آدرس"
              value={form.address}
              onChange={(e) => updateForm('address', e.target.value)}
              disabled={Boolean(form.existing_user_id)}
              placeholder="آدرس محل سکونت"
            />
          )}
        </div>
      </div>
    </div>
  );
}

/* ═══════════════════════════════════════════════
   مرحله ۳ — اطلاعات قرارداد
   ═══════════════════════════════════════════════ */

function Step3({ form, updateForm }) {
  return (
    <div className="space-y-6">
      <div>
        <h3 className="text-lg font-semibold text-text-primary mb-1">اطلاعات قرارداد</h3>
        <p className="text-sm text-text-muted">شماره قرارداد و بازه‌ی زمانی آن را مشخص کنید</p>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4">
        <Input
          label="شماره قرارداد"
          value={form.contract_number}
          onChange={(e) => updateForm('contract_number', e.target.value)}
          placeholder="در حال بارگذاری..."
          required
        />
        <JalaliDatePicker
          label="تاریخ شروع"
          value={form.start_date}
          onChange={(val) => updateForm('start_date', val)}
          required
        />
        <JalaliDatePicker
          label="تاریخ پایان"
          value={form.end_date}
          minDate={form.start_date || null}
          onChange={(val) => updateForm('end_date', val)}
          required
        />
        <Input
          inputMode="numeric"
          label="مبلغ کل قرارداد (ریال)"
          value={form.price}
          onChange={(e) => updateForm('price', formatAmountInput(e.target.value))}
          placeholder="مثلاً 100,000,000"
          required
        />
      </div>

      <div>
        <label className="block text-sm text-text-secondary mb-2">یادداشت</label>
        <textarea
          value={form.notes}
          onChange={(e) => updateForm('notes', e.target.value)}
          rows={3}
          className="w-full bg-bg-base border border-border-base rounded-field px-4 py-2.5 text-sm text-text-primary focus:outline-none focus:border-brand-500"
          placeholder="یادداشت اختیاری..."
        />
      </div>

      <div className="bg-info/10 border border-info/30 rounded-field p-3">
        <p className="text-xs text-text-secondary leading-relaxed">
          <span className="font-medium text-info">نکته:</span> تاریخ شروع و پایان قرارداد، پیش‌فرض دستگاه‌های این قرارداد هم است. در مرحله‌ی بعد می‌توانید برای هر دستگاه تاریخ جدا تنظیم کنید.
        </p>
      </div>
    </div>
  );
}

/* ═══════════════════════════════════════════════
   مرحله ۴ — انتخاب دستگاه‌ها
   ═══════════════════════════════════════════════ */

function Step4({ form, updateForm }) {
  const [search, setSearch] = useState('');
  const [addModalOpen, setAddModalOpen] = useState(false);

  const fetchDevices = useCallback(
    () => fetchAllPages(devicesAPI.list, { in_warehouse: 'true', page_size: 200 }),
    [],
  );

  const { data: devices, loading, error, refetch } = useApi(fetchDevices, []);

  const filtered = (devices || []).filter((d) => {
    if (!search) return true;
    return d.imei.includes(search) || (d.sim_number && d.sim_number.includes(search));
  });

  const toggleDevice = (device) => {
    const isSelected = form.devices.some((d) => d.device_id === device.id);
    if (isSelected) {
      updateForm('devices', form.devices.filter((d) => d.device_id !== device.id));
    } else {
      updateForm('devices', [
        ...form.devices,
        {
          device_id: device.id,
          device_imei: device.imei,
          device_model: device.device_model_name || '',
          start_date: form.start_date,
          end_date: form.end_date,
        },
      ]);
    }
  };

  const updateDeviceDates = (deviceId, key, value) => {
    updateForm('devices', form.devices.map((d) =>
      d.device_id === deviceId
        ? key === 'start_date'
          ? { ...d, start_date: value, end_date: d.end_date && value && d.end_date < value ? '' : d.end_date }
          : { ...d, [key]: value }
        : d
    ));
  };

  // وقتی دستگاه جدید اضافه شد
  const handleDeviceAdded = (newDevice) => {
    refetch();

    // خودکار انتخابش کن
    updateForm('devices', [
      ...form.devices,
      {
        device_id: newDevice.id,
        device_imei: newDevice.imei,
        device_model: newDevice.device_model_name || '',
        start_date: form.start_date,
        end_date: form.end_date,
      },
    ]);
  };

  if (loading) return <LoadingSpinner />;
  if (error) return <div className="text-danger text-sm">خطا در دریافت دستگاه‌ها</div>;

  return (
    <div className="space-y-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h3 className="text-lg font-semibold text-text-primary mb-1">انتخاب دستگاه‌ها</h3>
          <p className="text-sm text-text-muted">
            از دستگاه‌های موجود در انبار انتخاب کنید. برای هر دستگاه می‌توانید تاریخ جدا تنظیم کنید.
          </p>
        </div>
        <Button
          type="button"
          icon={Plus}
          onClick={() => setAddModalOpen(true)}
        >
          افزودن دستگاه جدید
        </Button>
      </div>

      {(!devices || devices.length === 0) ? (
        <div className="py-12 text-center bg-bg-base border border-border-base rounded-card">
          <Package size={40} className="text-text-muted mx-auto mb-3" />
          <p className="text-sm text-text-muted mb-2">هیچ دستگاهی در انبار موجود نیست</p>
          <p className="text-xs text-text-muted mb-4">می‌توانید همین حالا دستگاه جدید اضافه کنید</p>
          <Button
            type="button"
            icon={Plus}
            onClick={() => setAddModalOpen(true)}
          >
            افزودن دستگاه جدید
          </Button>
        </div>
      ) : (
        <>
          <Input
            icon={Hash}
            placeholder="جستجوی IMEI یا شماره SIM..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />

          <div className="bg-brand-500/10 border border-brand-500/30 rounded-field p-3 flex items-center justify-between">
            <span className="text-xs text-text-secondary">
              انتخاب‌شده: <span className="font-mono font-bold text-brand-400">{form.devices.length}</span> دستگاه
            </span>
            <button
              type="button"
              onClick={() => setAddModalOpen(true)}
              className="text-xs text-brand-400 hover:text-brand-500 transition-colors flex items-center gap-1"
            >
              <Plus size={14} />
              افزودن دستگاه
            </button>
          </div>

          <div className="space-y-3 max-h-96 overflow-y-auto">
            {filtered.map((device) => {
              const isSelected = form.devices.some((d) => d.device_id === device.id);
              const selectedData = form.devices.find((d) => d.device_id === device.id);

              return (
                <div
                  key={device.id}
                  className={`rounded-card border transition-all
                    ${isSelected ? 'border-brand-500 bg-brand-500/5' : 'border-border-base'}`}
                >
                  <button
                    type="button"
                    onClick={() => toggleDevice(device)}
                    className="w-full p-3 text-right flex items-center gap-3"
                  >
                    <div className={`w-5 h-5 rounded border-2 flex items-center justify-center flex-shrink-0
                      ${isSelected ? 'bg-brand-500 border-brand-500' : 'border-border-base'}`}>
                      {isSelected && <Check size={12} className="text-bg-base" />}
                    </div>
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2">
                        <span data-latin-digits="true" className="font-mono text-sm text-text-primary">{device.imei}</span>
                        {device.device_model_name && (
                          <Badge variant="brand">{device.device_model_name}</Badge>
                        )}
                      </div>
                      {device.sim_number && (
                        <div data-latin-digits="true" className="text-[10px] text-text-muted font-mono mt-1">
                          SIM: {device.sim_number}
                        </div>
                      )}
                    </div>
                  </button>

                  {isSelected && selectedData && (
                    <div className="px-3 pb-3 pt-1 grid grid-cols-1 md:grid-cols-2 gap-3 border-t border-border-base mt-2">
                      <JalaliDatePicker
                        label="تاریخ شروع دستگاه"
                        value={selectedData.start_date}
                        minDate={form.start_date}
                        maxDate={form.end_date || null}
                        onChange={(val) => updateDeviceDates(device.id, 'start_date', val)}
                      />
                      <JalaliDatePicker
                        label="تاریخ پایان دستگاه"
                        value={selectedData.end_date}
                        minDate={selectedData.start_date || form.start_date}
                        maxDate={form.end_date || null}
                        onChange={(val) => updateDeviceDates(device.id, 'end_date', val)}
                      />
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}

      <AddDeviceModal
        open={addModalOpen}
        onClose={() => setAddModalOpen(false)}
        onSuccess={handleDeviceAdded}
      />
    </div>
  );
}

/* ═══════════════════════════════════════════════
   مرحله ۵ — پرداخت اولیه
   ═══════════════════════════════════════════════ */

function formatAmountInput(value) {
  const digits = String(value ?? '').replace(/[^0-9]/g, '');
  return digits ? digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',') : '';
}

function formatCustomInstallmentAmounts(value) {
  return String(value ?? '').split(/([؛;\n])/).map((part) => {
    if (part === '؛' || part === ';' || part === '\n') return part;
    return formatAmountInput(part);
  }).join('');
}

function parseAmountInput(value) {
  const digits = String(value ?? '').replace(/[^0-9]/g, '');
  return digits ? Number(digits) : 0;
}

function Step5({ form, updateForm, setError }) {
  const [payment, setPayment] = useState({
    amount: '',
    payment_date: todayGregorian(),
    description: 'پیش‌پرداخت زمان عقد قرارداد',
  });
  const plan = form.installment_plan || {
    enabled: false, interval_months: 3, installment_count: 4,
    calculation_mode: 'equal', surplus_policy: 'credit', custom_amounts_text: '',
  };
  const updatePlan = (field, value) => {
    setError('');
    updateForm('installment_plan', { ...plan, [field]: value, saved: false });
  };

  const addPayment = () => {
    if (!payment.amount || parseAmountInput(payment.amount) <= 0) return;
    updateForm('payments', [...form.payments, {
      ...payment,
      amount: parseAmountInput(payment.amount),
    }]);
    if (plan.enabled) {
      updateForm('installment_plan', { ...plan, saved: false });
    }
    setPayment({
      amount: '',
      payment_date: todayGregorian(),
      description: '',
    });
  };

  const removePayment = (idx) => {
    updateForm('payments', form.payments.filter((_, i) => i !== idx));
    if (plan.enabled) {
      updateForm('installment_plan', { ...plan, saved: false });
    }
  };

  const totalAmount = form.payments.reduce((sum, item) => sum + Number(item.amount), 0);
  const scheduledAmount = Math.max(parseAmountInput(form.price) - totalAmount, 0);
  const count = Math.max(Number(plan.installment_count) || 1, 1);
  const equalBase = Math.floor(scheduledAmount / count);
  const equalLast = scheduledAmount - equalBase * (count - 1);

  const saveInstallmentPlan = () => {
    if (scheduledAmount <= 0) {
      setError('پس از کسر دریافتی‌ها، مبلغی برای تقسیط باقی نمانده است');
      return;
    }
    if (!Number.isInteger(Number(plan.installment_count)) || Number(plan.installment_count) < 1 || Number(plan.installment_count) > 120) {
      setError('تعداد اقساط باید بین ۱ تا ۱۲۰ باشد');
      return;
    }
    if (!Number.isInteger(Number(plan.interval_months)) || Number(plan.interval_months) < 1 || Number(plan.interval_months) > 120) {
      setError('فاصله اقساط باید بین ۱ تا ۱۲۰ ماه باشد');
      return;
    }
    if (plan.calculation_mode === 'custom') {
      const amounts = String(plan.custom_amounts_text || '').split(/[؛;\n]/).map((value) => parseAmountInput(value.trim()));
      if (amounts.length !== Number(plan.installment_count) || amounts.some((value) => value <= 0) || amounts.reduce((sum, value) => sum + value, 0) !== scheduledAmount) {
        setError('مبالغ اقساط باید به تعداد اقساط وارد شوند و مجموعشان دقیقاً برابر مبلغ قابل تقسیط باشد');
        return;
      }
    }
    setError('');
    updateForm('installment_plan', { ...plan, enabled: true, saved: true });
  };

  return (
    <div className="space-y-6">
      <div>
        <h3 className="text-lg font-semibold text-text-primary mb-1">دریافتی و برنامه اقساط</h3>
        <p className="text-sm text-text-muted">
          مبلغ قرارداد مستقل از دریافتی‌هاست. مبالغی که هنگام عقد دریافت می‌شوند از مبلغ قابل تقسیط کسر خواهند شد.
        </p>
      </div>

      <div className="bg-bg-base border border-border-base rounded-card p-4 space-y-3">
        <h4 className="text-xs font-medium text-text-muted">ثبت دریافتی زمان عقد قرارداد</h4>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <Input
            inputMode="numeric"
            label="مبلغ دریافتی (ریال)"
            value={payment.amount}
            onChange={(e) => setPayment({ ...payment, amount: formatAmountInput(e.target.value) })}
            placeholder="مثلاً 20,000,000"
          />
          <JalaliDatePicker
            label="تاریخ واقعی دریافت وجه"
            value={payment.payment_date}
          maxDate={todayGregorian()}
            onChange={(val) => setPayment({ ...payment, payment_date: val })}
          />
        </div>
        <Input
          label="توضیحات"
          value={payment.description}
          onChange={(e) => setPayment({ ...payment, description: e.target.value })}
          placeholder="توضیحات اختیاری"
        />
        <div className="flex justify-end">
          <Button type="button" onClick={addPayment} icon={Plus} size="sm">ثبت دریافتی</Button>
        </div>
      </div>

      {form.payments.length > 0 && (
        <div className="space-y-2">
          <h4 className="text-xs font-medium text-text-muted">دریافتی‌های ثبت‌شده</h4>
          {form.payments.map((item, idx) => (
            <div key={idx} className="flex items-center justify-between p-3 bg-bg-base border border-border-base rounded-field">
              <div className="flex-1 min-w-0">
                <div className="font-mono text-sm text-text-primary">{Number(item.amount).toLocaleString('fa-IR')} ریال</div>
                <div className="text-[10px] text-text-muted font-mono mt-1">{toJalali(item.payment_date)}</div>
                {item.description && <div className="text-[10px] text-text-muted mt-1">{item.description}</div>}
              </div>
              <button type="button" onClick={() => removePayment(idx)} className="p-1.5 rounded-field text-text-muted hover:bg-danger/10 hover:text-danger transition-colors">
                <Trash2 size={14} />
              </button>
            </div>
          ))}
          <div className="flex items-center justify-between p-3 bg-brand-500/10 border border-brand-500/30 rounded-field">
            <span className="text-sm text-text-secondary">مجموع دریافتی زمان عقد</span>
            <span className="font-mono text-sm font-bold text-brand-400">{totalAmount.toLocaleString('fa-IR')} ریال</span>
          </div>
        </div>
      )}

      <div className="border border-border-base rounded-card p-4 space-y-4">
        <label className="flex items-center gap-2 text-sm text-text-primary cursor-pointer">
          <input type="checkbox" checked={Boolean(plan.enabled)} onChange={(e) => updatePlan('enabled', e.target.checked)} className="accent-brand-500" />
          برای مانده قرارداد برنامه اقساط ایجاد شود
        </label>
        {plan.enabled && (
          <>
            <div className="flex items-center justify-between text-xs">
              <span className="text-text-muted">مبلغ قابل تقسیط</span>
              <strong className="font-mono text-text-primary">{scheduledAmount.toLocaleString('fa-IR')} ریال</strong>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <Input type="number" min={1} max={120} step={1} label="تعداد اقساط" value={plan.installment_count} onChange={(e) => updatePlan('installment_count', e.target.value)} onBlur={(e) => updatePlan('installment_count', String(Math.min(120, Math.max(1, Math.floor(Number(e.target.value) || 1)))))} />
              <Input type="number" min={1} max={120} step={1} label="فاصله هر قسط (ماه)" value={plan.interval_months} onChange={(e) => updatePlan('interval_months', e.target.value)} onBlur={(e) => updatePlan('interval_months', String(Math.min(120, Math.max(1, Math.floor(Number(e.target.value) || 1)))))} />
              <Select label="روش محاسبه مبلغ اقساط" value={plan.calculation_mode} onChange={(e) => updatePlan('calculation_mode', e.target.value)} options={[
                { value: 'equal', label: 'اقساط مساوی' },
                { value: 'custom', label: 'مبلغ دلخواه برای هر قسط' },
              ]} />
              <Select label="نحوه مدیریت مازاد دریافتی" value={plan.surplus_policy} onChange={(e) => updatePlan('surplus_policy', e.target.value)} options={[
                { value: 'credit', label: 'نگهداری به‌عنوان اعتبار مشتری' },
                { value: 'future', label: 'تخصیص به اقساط آینده' },
              ]} />
            </div>
            {plan.calculation_mode === 'custom' ? (
              <Input label="مبالغ اقساط به ترتیب (با نقطه‌ویرگول جدا کنید)" value={plan.custom_amounts_text || ''} onChange={(e) => updatePlan('custom_amounts_text', formatCustomInstallmentAmounts(e.target.value))} placeholder="مثلاً 20,000,000؛ 20,000,000؛ 40,000,000" />
            ) : (
              <div className="text-xs text-text-secondary bg-bg-base rounded-field p-3">
                مبلغ هر یک از {count - 1} قسط اول: {equalBase.toLocaleString('fa-IR')} ریال
                <br />
                مبلغ قسط آخر با احتساب باقیمانده: {equalLast.toLocaleString('fa-IR')} ریال
              </div>
            )}
            <p className="text-[10px] text-text-muted leading-5">
              سررسید اولین قسط از تاریخ شروع همین قرارداد و به‌اندازه فاصله انتخاب‌شده محاسبه می‌شود؛ سررسید اقساط بعدی نیز با همان فاصله ادامه پیدا می‌کند.
            </p>
            <div className="flex items-center justify-end gap-3">
              {plan.saved && <span className="text-xs text-success">برنامه اقساط ثبت شده است</span>}
              <Button type="button" onClick={saveInstallmentPlan} icon={Check} size="sm">ثبت اقساط</Button>
            </div>
          </>
        )}
      </div>

      <div className="bg-info/10 border border-info/30 rounded-field p-3">
        <p className="text-xs text-text-secondary leading-relaxed">
          ثبت دریافتی اختیاری است. اگر برنامه اقساطی هم نسازید، می‌توانید بعداً از صفحه قرارداد دریافتی‌های جدید را ثبت کنید.
        </p>
      </div>
    </div>
  );
}

function Step6({ form }) {
  const totalAmount = form.payments.reduce((sum, p) => sum + Number(p.amount), 0);

  return (
    <div className="space-y-6">
      <div>
        <h3 className="text-lg font-semibold text-text-primary mb-1">خلاصه و تأیید</h3>
        <p className="text-sm text-text-muted">اطلاعات را مرور کنید و در صورت صحت، ثبت کنید</p>
      </div>

      <div className="space-y-3">
        <h4 className="text-xs font-medium text-text-muted">نوع مشتری</h4>
        <Badge variant={form.customer_type === 'organization' ? 'brand' : 'info'}>
          {form.customer_type === 'organization' ? 'سازمانی' : 'شخصی'}
        </Badge>
      </div>

      <div className="pt-4 border-t border-border-base space-y-3">
        <h4 className="text-xs font-medium text-text-muted">اطلاعات مشتری</h4>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-sm">
          {form.customer_type === 'organization' && (
            <>
              <SummaryItem label="نام سازمان" value={form.organization_name} />
              {form.registration_number && <SummaryItem label="شماره ثبت" value={form.registration_number} mono />}
              {form.economy_code && <SummaryItem label="کد اقتصادی" value={form.economy_code} mono />}
              {form.organization_phone && <SummaryItem label="تلفن سازمان" value={form.organization_phone} mono />}
            </>
          )}
          <SummaryItem label="نام کاربری" value={form.username} mono />
          <SummaryItem label="نام و نام خانوادگی" value={`${form.first_name} ${form.last_name}`} />
          <SummaryItem label="موبایل" value={form.mobile} mono />
          {form.national_id && <SummaryItem label="کد ملی" value={form.national_id} mono />}
          {form.customer_type === 'personal' && form.address && (
            <div className="md:col-span-2">
              <SummaryItem label="آدرس" value={form.address} />
            </div>
          )}
        </div>
      </div>

      <div className="pt-4 border-t border-border-base space-y-3">
        <h4 className="text-xs font-medium text-text-muted">اطلاعات قرارداد</h4>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-sm">
          <SummaryItem label="شماره قرارداد" value={form.contract_number} mono />
          <SummaryItem label="تاریخ شروع" value={toJalali(form.start_date)} mono />
          <SummaryItem label="تاریخ پایان" value={toJalali(form.end_date)} mono />
          <SummaryItem label="مبلغ کل قرارداد" value={`${parseAmountInput(form.price).toLocaleString('fa-IR')} ریال`} />
        </div>
        {form.notes && (
          <div>
            <div className="text-[10px] text-text-muted mb-1">یادداشت</div>
            <p className="text-xs text-text-secondary">{form.notes}</p>
          </div>
        )}
      </div>

      <div className="pt-4 border-t border-border-base space-y-3">
        <h4 className="text-xs font-medium text-text-muted">
          دستگاه‌ها ({form.devices.length})
        </h4>
        <div className="space-y-2">
          {form.devices.map((d) => (
            <div key={d.device_id} className="flex items-center justify-between p-2 bg-bg-base border border-border-base rounded-field text-xs">
              <div className="flex items-center gap-2">
                <span data-latin-digits="true" className="font-mono text-text-primary">{d.device_imei || `#${d.device_id}`}</span>
                {d.device_model && (
                  <span className="text-text-muted">({d.device_model})</span>
                )}
              </div>
              <span className="text-text-muted font-mono">
                {toJalali(d.start_date)} → {toJalali(d.end_date)}
              </span>
            </div>
          ))}
        </div>
      </div>

      {form.payments.length > 0 && (
        <div className="pt-4 border-t border-border-base space-y-3">
          <h4 className="text-xs font-medium text-text-muted">
            دریافتی‌های زمان عقد ({form.payments.length})
          </h4>
          <div className="space-y-2">
            {form.payments.map((p, idx) => (
              <div key={idx} className="flex items-center justify-between p-2 bg-bg-base border border-border-base rounded-field text-xs">
                <span className="font-mono text-text-primary">
                  {Number(p.amount).toLocaleString('fa-IR')} ریال
                </span>
                <span className="text-text-muted font-mono">{toJalali(p.payment_date)}</span>
              </div>
            ))}
          </div>
          <div className="flex items-center justify-between p-3 bg-brand-500/10 border border-brand-500/30 rounded-field">
            <span className="text-sm text-text-secondary">مجموع</span>
            <span className="font-mono text-base font-bold text-brand-400">
              {totalAmount.toLocaleString('fa-IR')} ریال
            </span>
          </div>
        </div>
      )}

      {form.installment_plan?.enabled && form.installment_plan?.saved && (
        <div className="pt-4 border-t border-border-base space-y-3">
          <h4 className="text-xs font-medium text-text-muted">برنامه اقساط</h4>
          <div className="grid grid-cols-2 gap-3 text-sm">
            <SummaryItem label="مبلغ قابل تقسیط" value={`${Math.max(parseAmountInput(form.price) - totalAmount, 0).toLocaleString('fa-IR')} ریال`} />
            <SummaryItem label="تعداد اقساط" value={form.installment_plan.installment_count} />
            <SummaryItem label="فاصله اقساط" value={`${form.installment_plan.interval_months} ماه`} />
            <SummaryItem label="روش محاسبه" value={form.installment_plan.calculation_mode === 'equal' ? 'اقساط مساوی' : 'مبالغ دلخواه'} />
            <SummaryItem label="مازاد دریافتی" value={form.installment_plan.surplus_policy === 'future' ? 'تخصیص به اقساط آینده' : 'اعتبار مشتری'} />
          </div>
        </div>
      )}

      <div className="bg-success/10 border border-success/30 rounded-field p-3 flex items-start gap-2">
        <CheckCircle2 size={16} className="text-success flex-shrink-0 mt-0.5" />
        <p className="text-xs text-text-secondary leading-relaxed">
          با کلیک روی <span className="font-medium text-success">«ثبت قرارداد»</span>، قرارداد به سازمان و مدیر انتخاب‌شده متصل می‌شود؛ حساب موجود حفظ می‌شود یا در صورت نیاز حساب جدید ساخته خواهد شد.
        </p>
      </div>
    </div>
  );
}

function SummaryItem({ label, value, mono }) {
  return (
    <div>
      <div className="text-[10px] text-text-muted mb-0.5">{label}</div>
      <div className={`text-sm text-text-primary ${mono ? 'font-mono' : ''}`}>{value || '—'}</div>
    </div>
  );
}
import Form from '../components/Form.jsx';
import { useState, useMemo, useCallback, useEffect } from 'react';
import {
  ArrowRight, Building2, User as UserIcon, Package, CreditCard,
  Pencil, Trash2, Unlink, Plus, Hash, Phone, MapPin,
  RotateCw, Ban, CheckCircle2, AlertTriangle, XCircle,
  History,
} from 'lucide-react';
import PageHeader from '../components/PageHeader';
import Card from '../components/Card';
import Badge from '../components/Badge';
import { getManagementStatus } from '../utils/deviceStatus';
import Button from '../components/Button';
import Input from '../components/Input';
import Select from '../components/Select';
import Modal from '../components/Modal';
import AddDeviceModal from '../components/AddDeviceModal';
import ActionMenu from '../components/ActionMenu';
import DeviceHistoryModal from '../components/DeviceHistoryModal';
import LoadingSpinner from '../components/LoadingSpinner';
import ErrorState from '../components/ErrorState';
import JalaliDatePicker from '../components/JalaliDatePicker';
import { useAuth } from '../context/AuthContext';
import { subscriptionsAPI, subscriptionPaymentsAPI } from '../api/services/subscriptions';
import { organizationsAPI } from '../api/services/organizations';
import { devicesAPI } from '../api/services/fleet';
import { usersAPI } from '../api/services/fleet';
import { useApi } from '../hooks/useApi';
import { formatJalaliDateTime, nextGregorianDate, toJalali, toPersianDigits, todayGregorian } from '../utils/dateUtils';
import { useParams, useNavigate, useSearchParams } from 'react-router-dom';
import { fetchAllPages } from '../utils/fetchAllPages';
import { paymentChangeFieldLabels, paymentChangeDateFields, formatPaymentChangeFieldValue } from '../utils/paymentChangeFields';
import { getApiErrorMessages } from '../utils/apiErrorMessage.js';
import { buildContractDeviceBatch, getContractEditRemoveDeviceIds, isValidContractDeviceDateRange } from '../utils/subscriptionEdit.js';

const statusMap = {
  active:    { label: 'فعال',          variant: 'success' },
  pending:   { label: 'در انتظار شروع', variant: 'info'    },
  suspended: { label: 'تعلیق‌شده',      variant: 'warning' },
  expired:   { label: 'منقضی',         variant: 'muted'   },
  cancelled: { label: 'لغو‌شده',        variant: 'danger'  },
};

const getContractDeviceStatus = (device, isSiteAdmin = false) => {
  const relation = device.replacement_relation;

  let relationLabel = 'آزاد';
  let relationVariant = 'neutral';

  if (device.is_active && relation?.direction === 'replacement') {
    relationLabel = relation.replacement_type === 'temporary_repair'
      ? 'جایگزین موقت'
      : 'جایگزین دائم';
    relationVariant = relation.replacement_type === 'temporary_repair' ? 'warning' : 'brand';
  } else if (device.is_active && relation?.direction === 'replaced') {
    relationLabel = 'اصلی - جایگزین شده';
    relationVariant = 'info';
  } else if (device.is_active) {
    relationLabel = 'اصلی';
    relationVariant = 'info';
  }

  const management = isSiteAdmin ? getManagementStatus(device.management_status) : null;
  const showManagementStatus = Boolean(
    isSiteAdmin && device.management_status
  );

  return { relationLabel, relationVariant, management, showManagementStatus };
};

export default function SubscriptionDetail() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { isSiteAdmin } = useAuth();

  const fetchSubscription = useCallback(async () => {
    return await subscriptionsAPI.get(id);
  }, [id]);

  const { data: subscription, loading, error, refetch } =
    useApi(fetchSubscription, [id]);

  const isOrg = subscription?.customer_type === 'organization';

  // ═══ State مودال‌ها ═══
  const [editModalOpen, setEditModalOpen] = useState(false);
  const [editForm, setEditForm] = useState({ start_date: '', end_date: '', notes: '', remove_device_ids: [], add_devices: [], remove_added_device_indices: [] });
  const [editCustomer, setEditCustomer] = useState({});
  const [editNewDevice, setEditNewDevice] = useState({ device_ids: [], start_date: '', end_date: '' });
  const [editAddDeviceModalOpen, setEditAddDeviceModalOpen] = useState(false);
  const [editDevicePickerModalOpen, setEditDevicePickerModalOpen] = useState(false);
  const [editCustomerLoading, setEditCustomerLoading] = useState(false);
  const [editCustomerLoadFailed, setEditCustomerLoadFailed] = useState(false);
  const [renewModalOpen, setRenewModalOpen] = useState(false);
  const [renewForm, setRenewForm] = useState({
    new_end_date: '',
    notes: '',
    add_devices: [],
    remove_device_ids: [],
    payments: [],
    customer_changes: {},
  });
  const [renewCustomer, setRenewCustomer] = useState({});
  const [renewCustomerLoading, setRenewCustomerLoading] = useState(false);
  const [renewCustomerLoadFailed, setRenewCustomerLoadFailed] = useState(false);
  const [renewSections, setRenewSections] = useState({
    info: true,
    customer: false,
    payments: false,
  });

  const toggleRenewSection = (section) => {
    setRenewSections((prev) => ({ ...prev, [section]: !prev[section] }));
  };
  const [renewPaymentDraft, setRenewPaymentDraft] = useState({
    amount: '',
    payment_date: todayGregorian(),
    description: '',
  });

  const [deviceModalOpen, setDeviceModalOpen] = useState(false);
  const [deviceForm, setDeviceForm] = useState({
    device_ids: [],
    start_date: '',
    end_date: '',
  });

  const [paymentModalOpen, setPaymentModalOpen] = useState(false);
  const [reversalModalOpen, setReversalModalOpen] = useState(false);
  const [reversalPaymentId, setReversalPaymentId] = useState(null);
  const [reversalForm, setReversalForm] = useState({ amount: '', reason: '' });
  const [allocationModalOpen, setAllocationModalOpen] = useState(false);
  const [allocationPaymentId, setAllocationPaymentId] = useState(null);
  const [allocationForm, setAllocationForm] = useState({ allocation_mode: 'manual', allocations: {} });
  const [planRevisionModalOpen, setPlanRevisionModalOpen] = useState(false);
  const [planRevisionForm, setPlanRevisionForm] = useState({
    installment_count: 4,
    interval_months: 3,
    calculation_mode: 'equal',
    surplus_policy: 'credit',
    first_due_date: '',
    custom_amounts_text: '',
    contract_price: '',
  });
  const [paymentForm, setPaymentForm] = useState({
    amount: '',
    payment_date: todayGregorian(),
    description: '',
    allocation_mode: 'automatic',
    allocations: {},
  });

  const [cancelModalOpen, setCancelModalOpen] = useState(false);

  const [saving, setSaving] = useState(false);
  const [actionError, setActionError] = useState('');
  const [deviceHistoryId, setDeviceHistoryId] = useState(null);

  // ═══ لیست دستگاه‌های انبار ═══
  const fetchWarehouseDevices = useCallback(async () => {
    if (!deviceModalOpen && !renewModalOpen && !editModalOpen) return [];
    return fetchAllPages(devicesAPI.list, { in_warehouse: 'true', page_size: 200 });
  }, [deviceModalOpen, renewModalOpen, editModalOpen]);

  const {
    data: warehouseDevices,
    loading: warehouseDevicesLoading,
    error: warehouseDevicesError,
    refetch: refetchWarehouseDevices,
  } = useApi(
    fetchWarehouseDevices,
    [deviceModalOpen, renewModalOpen, editModalOpen]
  );

  const warehouseOptions = useMemo(() => {
    return (warehouseDevices || []).map((d) => ({
      value: d.id,
      label: `${d.imei} ${d.device_model_name ? `(${d.device_model_name})` : ''}`,
    }));
  }, [warehouseDevices]);

  // ═══ تمدید ═══
  const openEditModal = async (deviceIdToRemove = null) => {
    const customerDefaults = isOrg
      ? { name: '', code: '', registration_number: '', economy_code: '', phone: '', email: '', address: '', website: '' }
      : { first_name: '', last_name: '', mobile: '', national_id: '', address: '' };

    setEditForm({
      start_date: subscription.start_date,
      end_date: subscription.end_date,
      notes: subscription.notes || '',
      // When launched from a device row, preselect that contract assignment for removal.
      remove_device_ids: getContractEditRemoveDeviceIds(deviceIdToRemove),
      add_devices: [],
      remove_added_device_indices: [],
    });
    setEditCustomer(customerDefaults);
    setEditNewDevice({ device_ids: [], start_date: subscription.start_date, end_date: subscription.end_date });
    setActionError('');
    setEditCustomerLoadFailed(false);
    setEditCustomerLoading(true);
    setEditModalOpen(true);

    try {
      if (isOrg && subscription.organization) {
        const org = await organizationsAPI.get(subscription.organization);
        setEditCustomer({
          name: org.name || '', code: org.code || '', registration_number: org.registration_number || '',
          economy_code: org.economy_code || '', phone: org.phone || '', email: org.email || '',
          address: org.address || '', website: org.website || '',
        });
      } else if (!isOrg && subscription.user) {
        const user = await usersAPI.get(subscription.user);
        setEditCustomer({
          first_name: user.first_name || '', last_name: user.last_name || '', mobile: user.mobile || '',
          national_id: user.national_id || '', address: user.address || '',
        });
      } else {
        throw new Error('شناسه مشتری برای بارگذاری اطلاعات کامل در دسترس نیست.');
      }
    } catch (err) {
      console.error('Error loading customer details for edit:', err);
      setEditCustomerLoadFailed(true);
      setActionError('اطلاعات مشتری برای ویرایش کامل بارگذاری نشد. فرم را ببندید و دوباره باز کنید؛ تا زمان بارگذاری موفق، ذخیره تغییرات غیرفعال است.');
    } finally {
      setEditCustomerLoading(false);
    }
  };

  const handleModify = async (e) => {
    e.preventDefault();
    if (editCustomerLoading || editCustomerLoadFailed) {
      setActionError('تا زمان بارگذاری موفق اطلاعات کامل مشتری، امکان ذخیره ویرایش وجود ندارد.');
      return;
    }
    if (!editForm.start_date || !editForm.end_date || editForm.start_date > editForm.end_date) {
      setActionError('بازه تاریخ قرارداد نامعتبر است.');
      return;
    }

    const customer_changes = isOrg
      ? editCustomer
      : editCustomer;

    setSaving(true);
    setActionError('');
    try {
      await subscriptionsAPI.modify(id, {
        contract_changes: {
          start_date: editForm.start_date,
          end_date: editForm.end_date,
          notes: editForm.notes,
        },
        customer_changes,
        remove_device_ids: editForm.remove_device_ids,
        add_devices: editForm.add_devices.filter((_, index) => !editForm.remove_added_device_indices.includes(index)),
      });
      setEditModalOpen(false);
      refetch();
    } catch (err) {
      console.error('Error modifying contract:', err);
      const msg = getApiErrorMessages(err).join('\n');
      setActionError(msg);
    } finally {
      setSaving(false);
    }
  };

  const toggleEditDeviceRemoval = (linkId) => {
    setEditForm((prev) => ({
      ...prev,
      remove_device_ids: prev.remove_device_ids.includes(linkId)
        ? prev.remove_device_ids.filter((id) => id !== linkId)
        : [...prev.remove_device_ids, linkId],
    }));
  };

  const addEditDevice = () => {
    if (!canAddDevices) {
      setActionError('افزودن دستگاه فقط برای قرارداد فعال یا در انتظار شروع مجاز است.');
      return false;
    }
    const deviceDates = (
      editNewDevice.start_date === subscription.start_date
      && editNewDevice.end_date === subscription.end_date
    ) ? { start_date: editForm.start_date, end_date: editForm.end_date }
      : { start_date: editNewDevice.start_date, end_date: editNewDevice.end_date };
    if (!editNewDevice.device_ids.length) {
      setActionError('حداقل یک دستگاه برای افزودن انتخاب کنید.');
      return false;
    }
    if (!isValidContractDeviceDateRange(
      deviceDates.start_date,
      deviceDates.end_date,
      editForm.start_date,
      editForm.end_date,
    )) {
      setActionError('بازه تاریخ دستگاه‌ها باید کاملاً داخل بازه قرارداد باشد.');
      return false;
    }
    const devicesToAdd = buildContractDeviceBatch(
      editNewDevice.device_ids,
      deviceDates.start_date,
      deviceDates.end_date,
      editForm.add_devices.map((item) => item.device_id),
    );
    if (!devicesToAdd.length) {
      setActionError('دستگاه‌های انتخاب‌شده قبلاً به فهرست افزودن اضافه شده‌اند.');
      return false;
    }
    setEditForm((prev) => ({ ...prev, add_devices: [...prev.add_devices, ...devicesToAdd] }));
    setEditNewDevice({ device_ids: [], start_date: editForm.start_date, end_date: editForm.end_date });
    setActionError('');
    return true;
  };

  const openRenewModal = useCallback(async () => {
    const customerDefaults = isOrg
      ? {
          name: subscription.organization_name || '',
          code: subscription.organization_code || '',
          registration_number: '',
          economy_code: '',
          phone: subscription.organization_phone || '',
          email: subscription.organization_email || '',
          address: '',
          website: '',
        }
      : {
          first_name: '',
          last_name: '',
          mobile: '',
          national_id: '',
          address: '',
        };

    setRenewForm({
      new_end_date: subscription.end_date,
      notes: '',
      add_devices: [],
      remove_device_ids: [],
      payments: [],
      customer_changes: {},
    });
    setRenewCustomer(customerDefaults);
    setRenewCustomerLoadFailed(false);
    setRenewPaymentDraft({
      amount: '',
      payment_date: todayGregorian(),
      description: '',
    });
    setActionError('');
    setRenewSections({ info: true, customer: false, devices: false, payments: false });
    setRenewCustomerLoading(true);
    setRenewModalOpen(true);

    try {
      if (isOrg) {
        if (!subscription.organization) {
          throw new Error('شناسه سازمان مشتری برای بارگذاری اطلاعات کامل در دسترس نیست.');
        }
        const org = await organizationsAPI.get(subscription.organization);
        setRenewCustomer({
          name: org.name || '',
          code: org.code || '',
          registration_number: org.registration_number || '',
          economy_code: org.economy_code || '',
          phone: org.phone || '',
          email: org.email || '',
          address: org.address || '',
          website: org.website || '',
        });
      } else {
        if (!subscription.user) {
          throw new Error('شناسه مشتری شخصی برای بارگذاری اطلاعات کامل در دسترس نیست.');
        }
        const user = await usersAPI.get(subscription.user);
        setRenewCustomer({
          first_name: user.first_name || '',
          last_name: user.last_name || '',
          mobile: user.mobile || '',
          national_id: user.national_id || '',
          address: user.address || '',
        });
      }
    } catch (err) {
      console.error('Error loading customer details for renewal:', err);
      setRenewCustomerLoadFailed(true);
      setActionError('اطلاعات کامل مشتری بارگذاری نشد. فرم تمدید را ببندید و دوباره باز کنید؛ تا زمان بارگذاری موفق، ثبت تمدید غیرفعال است.');
    } finally {
      setRenewCustomerLoading(false);
    }
  }, [isOrg, subscription]);

  // Deep-link renewal requests must use the same guarded customer-loading path.
  useEffect(() => {
    if (isSiteAdmin && searchParams.get('renew') === 'true' && subscription && subscription.status !== 'cancelled' && subscription.organization_status !== 'archived') {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      openRenewModal();
      setSearchParams({}, { replace: true });
    }
  }, [isSiteAdmin, subscription, searchParams, setSearchParams, openRenewModal]);

  const handleRenew = async (e) => {
    e.preventDefault();

    if (renewCustomerLoading || renewCustomerLoadFailed) {
      setActionError('تا زمان بارگذاری موفق اطلاعات کامل مشتری، امکان ثبت تمدید وجود ندارد.');
      return;
    }

    if (!renewForm.new_end_date || renewForm.new_end_date <= subscription.end_date) {
      setActionError('تاریخ پایان جدید باید بعد از تاریخ پایان فعلی باشد.');
      return;
    }

    setSaving(true);
    setActionError('');
    try {
      const customer_changes = isOrg
        ? {
            name: renewCustomer.name || '',
            code: renewCustomer.code || '',
            registration_number: renewCustomer.registration_number || '',
            economy_code: renewCustomer.economy_code || '',
            phone: renewCustomer.phone || '',
            email: renewCustomer.email || '',
            address: renewCustomer.address || '',
            website: renewCustomer.website || '',
          }
        : {
            first_name: renewCustomer.first_name || '',
            last_name: renewCustomer.last_name || '',
            mobile: renewCustomer.mobile || '',
            national_id: renewCustomer.national_id || '',
            address: renewCustomer.address || '',
          };

      await subscriptionsAPI.renew(id, {
        ...renewForm,
        customer_changes,
      });
      setRenewModalOpen(false);
      setRenewForm({
        new_end_date: '',
        notes: '',
        payments: [],
        customer_changes: {},
      });
      refetch();
    } catch (err) {
      console.error('Error renewing:', err);
      const msg = getApiErrorMessages(err).join('\n');
      setActionError(msg);
    } finally {
      setSaving(false);
    }
  };

  const addRenewPayment = () => {
    if (!renewPaymentDraft.amount || Number(renewPaymentDraft.amount) <= 0) {
      setActionError('مبلغ پرداخت باید بیشتر از صفر باشد.');
      return;
    }

    setRenewForm((prev) => ({
      ...prev,
      payments: [...prev.payments, {
        ...renewPaymentDraft,
        amount: Number(renewPaymentDraft.amount),
      }],
    }));
    setRenewPaymentDraft({
      amount: '',
      payment_date: todayGregorian(),
      description: '',
    });
    setActionError('');
  };

  // ═══ تغییر وضعیت ═══
  const handleStatusChange = async (action) => {
    let payload;
    if (action === 'suspend') {
      const reason = window.prompt('دلیل تعلیق قرارداد را وارد کنید:');
      if (reason === null || !reason.trim()) return;
      payload = { notes: reason.trim() };
    } else if (!confirm('آیا از فعال‌سازی مجدد قرارداد اطمینان دارید؟')) {
      return;
    }
    try {
      await subscriptionsAPI[action](id, payload);
      refetch();
    } catch (err) {
      console.error('Error:', err);
      const message = err.response?.data?.notes || err.response?.data?.detail || 'خطا در انجام عملیات';
      alert(Array.isArray(message) ? message[0] : message);
    }
  };

  // ═══ لغو قرارداد ═══
  const handleCancel = async () => {
    setSaving(true);
    try {
      await subscriptionsAPI.cancel(id);
      setCancelModalOpen(false);
      refetch();
    } catch (err) {
      console.error('Error cancelling:', err);
      alert('خطا در لغو قرارداد');
    } finally {
      setSaving(false);
    }
  };

  // ═══ افزودن دستگاه ═══
  const handleAddDevice = async (e) => {
    e.preventDefault();
    if (!canAddDevices) {
      setActionError('افزودن دستگاه فقط برای قرارداد فعال یا در انتظار شروع مجاز است.');
      return;
    }
    const startDate = deviceForm.start_date || subscription.start_date;
    const endDate = deviceForm.end_date || subscription.end_date;
    if (!deviceForm.device_ids.length) {
      setActionError('حداقل یک دستگاه برای افزودن انتخاب کنید.');
      return;
    }
    if (!isValidContractDeviceDateRange(
      startDate,
      endDate,
      subscription.start_date,
      subscription.end_date,
    )) {
      setActionError('بازه تاریخ دستگاه‌ها باید کاملاً داخل بازه قرارداد باشد.');
      return;
    }
    const devicesToAdd = buildContractDeviceBatch(
      deviceForm.device_ids,
      startDate,
      endDate,
    );
    if (!devicesToAdd.length) {
      setActionError('دستگاه‌های انتخاب‌شده معتبر نیستند.');
      return;
    }
    setSaving(true);
    setActionError('');
    try {
      // The modify endpoint adds the complete batch in one atomic operation.
      await subscriptionsAPI.modify(id, {
        contract_changes: {},
        customer_changes: {},
        remove_device_ids: [],
        add_devices: devicesToAdd,
      });
      setDeviceModalOpen(false);
      setDeviceForm({ device_ids: [], start_date: '', end_date: '' });
      refetch();
    } catch (err) {
      console.error('Error adding devices:', err);
      const msg = getApiErrorMessages(err).join('\n');
      setActionError(msg);
    } finally {
      setSaving(false);
    }
  };

  const openDeviceHistory = (deviceId) => {
    if (!isSiteAdmin || !deviceId) return;
    setDeviceHistoryId(deviceId);
  };

  const openDeviceEdit = (deviceId) => {
    navigate(`/panel/devices?device=${deviceId}&action=edit`);
  };



  // ═══ افزودن پرداخت ═══
  const handleAddPayment = async (e) => {
    e.preventDefault();
    setSaving(true);
    setActionError('');
    try {
      await subscriptionPaymentsAPI.create({
        subscription: Number(id),
        amount: Number(paymentForm.amount),
        payment_date: paymentForm.payment_date,
        description: paymentForm.description,
        allocation_mode: paymentForm.allocation_mode,
        allocations: paymentForm.allocation_mode === 'manual'
          ? Object.entries(paymentForm.allocations || {})
              .filter(([, amount]) => Number(amount) > 0)
              .map(([installment_id, amount]) => ({ installment_id: Number(installment_id), amount: Number(amount) }))
          : undefined,
      });
      setPaymentModalOpen(false);
      setPaymentForm({
        amount: '',
        payment_date: todayGregorian(),
            description: '',
        allocation_mode: 'automatic',
        allocations: {},
      });
      refetch();
    } catch (err) {
      console.error('Error adding payment:', err);
      const msg = getApiErrorMessages(err).join('\n');
      setActionError(msg);
    } finally {
      setSaving(false);
    }
  };

  const openPaymentReversalModal = (payment) => {
    setReversalPaymentId(payment.id);
    setReversalForm({ amount: '', reason: '' });
    setActionError('');
    setReversalModalOpen(true);
  };

  const handleReversePayment = async (e) => {
    e.preventDefault();
    if (!reversalPaymentId || !reversalForm.reason.trim()) {
      setActionError('ثبت دلیل برگشت پرداخت الزامی است.');
      return;
    }
    setSaving(true);
    setActionError('');
    try {
      await subscriptionPaymentsAPI.reverse(reversalPaymentId, {
        ...(reversalForm.amount.trim() ? { amount: reversalForm.amount.trim() } : {}),
        reason: reversalForm.reason.trim(),
      });
      setReversalModalOpen(false);
      setReversalPaymentId(null);
      setReversalForm({ amount: '', reason: '' });
      await refetch();
    } catch (err) {
      console.error('Error reversing payment:', err);
      setActionError(getApiErrorMessages(err).join('\n'));
    } finally {
      setSaving(false);
    }
  };

  const openPlanRevisionModal = () => {
    const currentPlan = subscription.installment_plan;
    const firstUnpaid = currentPlan?.installments?.find((item) => Number(item.remaining_amount) > 0);
    setPlanRevisionForm({
      installment_count: currentPlan?.installment_count || 4,
      interval_months: currentPlan?.interval_months || 3,
      calculation_mode: currentPlan?.calculation_mode || 'equal',
      surplus_policy: currentPlan?.surplus_policy || 'credit',
      first_due_date: firstUnpaid?.due_date || '',
      custom_amounts_text: '',
      contract_price: '',
    });
    setActionError('');
    setPlanRevisionModalOpen(true);
  };

  const handleReviseInstallmentPlan = async (e) => {
    e.preventDefault();
    const plan = planRevisionForm;
    const count = Number(plan.installment_count);
    const interval = Number(plan.interval_months);
    if (!Number.isInteger(count) || count < 1 || count > 120 || !Number.isInteger(interval) || interval < 1 || interval > 120) {
      setActionError('تعداد و فاصله اقساط باید بین ۱ تا ۱۲۰ باشند.');
      return;
    }
    const customAmounts = plan.calculation_mode === 'custom'
      ? String(plan.custom_amounts_text || '').split(/[؛;\n]/).map((value) => Number(String(value).replace(/[^0-9]/g, '')))
      : [];
    if (plan.calculation_mode === 'custom' && (customAmounts.length !== count || customAmounts.some((value) => value <= 0))) {
      setActionError('برای هر قسط یک مبلغ صحیح و مثبت وارد کنید و مبالغ را با نقطه‌ویرگول جدا کنید.');
      return;
    }

    setSaving(true);
    setActionError('');
    try {
      const contractPrice = plan.contract_price
        ? Number(String(plan.contract_price).replace(/[^0-9]/g, ''))
        : undefined;
      if (plan.contract_price && (!Number.isInteger(contractPrice) || contractPrice <= 0)) {
        setActionError('مبلغ جدید قرارداد باید عدد صحیح و بیشتر از صفر باشد.');
        return;
      }
      await subscriptionsAPI.reviseInstallmentPlan(id, {
        contract_price: contractPrice,
        installment_count: count,
        interval_months: interval,
        calculation_mode: plan.calculation_mode,
        surplus_policy: plan.surplus_policy,
        first_due_date: plan.first_due_date || undefined,
        custom_amounts: customAmounts,
      });
      setPlanRevisionModalOpen(false);
      refetch();
    } catch (err) {
      const msg = getApiErrorMessages(err).join('\n');
      setActionError(msg);
    } finally {
      setSaving(false);
    }
  };

  const openAllocationModal = (payment) => {
    setAllocationPaymentId(payment.id);
    setAllocationForm({ allocation_mode: 'manual', allocations: {} });
    setActionError('');
    setAllocationModalOpen(true);
  };

  const handleAllocateExistingReceipt = async (e) => {
    e.preventDefault();
    if (!allocationPaymentId) return;
    setSaving(true);
    setActionError('');
    try {
      await subscriptionPaymentsAPI.allocate(allocationPaymentId, {
        allocation_mode: allocationForm.allocation_mode,
        allocations: allocationForm.allocation_mode === 'manual'
          ? Object.entries(allocationForm.allocations || {})
              .filter(([, amount]) => Number(amount) > 0)
              .map(([installment_id, amount]) => ({ installment_id: Number(installment_id), amount: Number(amount) }))
          : undefined,
      });
      setAllocationModalOpen(false);
      setAllocationPaymentId(null);
      refetch();
    } catch (err) {
      const msg = getApiErrorMessages(err).join('\n');
      setActionError(msg);
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <div className="space-y-6">
        <PageHeader title="جزئیات قرارداد" subtitle="در حال بارگذاری..." />
        <Card><LoadingSpinner /></Card>
      </div>
    );
  }

  if (error) {
    return (
      <div className="space-y-6">
        <PageHeader title="جزئیات قرارداد" subtitle="خطا در دریافت اطلاعات" />
        <Card><ErrorState error={error} onRetry={refetch} /></Card>
      </div>
    );
  }

  if (!subscription) return null;

  const st = statusMap[subscription.status] || statusMap.expired;
  const canAddDevices = ['active', 'pending'].includes(subscription.status)
    && !(isOrg && subscription.organization_status === 'archived');
  const daysLeft = subscription.days_until_expiry;
  const isCancelled = subscription.status === 'cancelled';
  const isArchivedCompany = isOrg && subscription.organization_status === 'archived';
  const canManageContract = isSiteAdmin && !isCancelled && !isArchivedCompany;
  const canEditContract = canManageContract && subscription.status !== 'expired';

  const customerName = isOrg
    ? subscription.organization_name || 'سازمان بدون نام'
    : subscription.user_name || 'مشتری بدون نام';

  const customerMeta = isOrg
    ? [subscription.organization_code && `کد سازمان: ${subscription.organization_code}`, subscription.organization_phone]
        .filter(Boolean)
        .join(' · ')
    : subscription.user?.username || '';

  const totalPayments = Number(subscription.total_payment_amount || 0);

  const sectionClass = 'border border-border-base rounded-2xl bg-bg-elevated overflow-hidden';

  return (
    <div className="space-y-5 pb-8">

      {/* Header */}
      <div className="flex items-center justify-between gap-4 flex-wrap">
        <div className="flex items-center gap-3 min-w-0">
          <button
            onClick={() => navigate(isSiteAdmin ? '/panel/subscriptions' : '/panel/dashboard')}
            className="p-2.5 rounded-xl text-text-muted hover:bg-bg-hover hover:text-text-primary transition-colors"
            aria-label="بازگشت"
          >
            <ArrowRight size={19} />
          </button>
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <h1 className="text-xl font-bold text-text-primary">جزئیات قرارداد</h1>
              <Badge variant={st.variant}>{st.label}</Badge>
              <span className={isOrg ? 'subscriptions-customer-type-badge' : undefined}>
                <Badge variant={isOrg ? 'brand' : 'info'}>{isOrg ? 'سازمانی' : 'شخصی'}</Badge>
              </span>
            </div>
            <div className="flex items-center gap-2 mt-1 text-xs text-text-muted">
              <span className="font-mono">{toPersianDigits(subscription.contract_number)}</span>
              <span>·</span>
              <span>{customerName}</span>
            </div>
          </div>
        </div>

        {canManageContract && (
          <div className="flex items-center gap-2 flex-wrap">
            {canEditContract && <Button variant="secondary" icon={Pencil} onClick={() => openEditModal()}>ویرایش قرارداد</Button>}
            <Button variant="secondary" icon={RotateCw} onClick={openRenewModal}>تمدید</Button>
            {['active', 'pending'].includes(subscription.status) && (
              <Button variant="secondary" icon={Ban} onClick={() => handleStatusChange('suspend')}>تعلیق</Button>
            )}
            {subscription.status === 'suspended' && daysLeft >= 0 && (
              <Button variant="secondary" icon={CheckCircle2} onClick={() => handleStatusChange('activate')}>فعال‌سازی</Button>
            )}
            {['active', 'pending', 'suspended'].includes(subscription.status) && (
              <Button variant="danger" icon={XCircle} onClick={() => setCancelModalOpen(true)}>لغو قرارداد</Button>
            )}
          </div>
        )}
      </div>

      {isArchivedCompany && (
        <div className="bg-warning/10 border border-warning/30 rounded-2xl p-4 flex items-start gap-3">
          <AlertTriangle size={20} className="text-warning flex-shrink-0 mt-0.5" />
          <div>
            <h4 className="text-sm font-semibold text-warning mb-1">شرکت بایگانی شده است</h4>
            <p className="text-xs text-text-secondary leading-6">
              این قرارداد فقط برای مشاهده سوابق در دسترس است. برای تمدید، تغییر قرارداد، ثبت یا برگشت پرداخت و تغییر دستگاه‌ها، ابتدا شرکت را از مسیر بازیابی خارج کنید.
            </p>
          </div>
        </div>
      )}

      {/* هشدارها */}
      {isCancelled && (
        <div className="bg-danger/10 border border-danger/30 rounded-2xl p-4 flex items-start gap-3">
          <XCircle size={20} className="text-danger flex-shrink-0 mt-0.5" />
          <div>
            <h4 className="text-sm font-semibold text-danger mb-1">این قرارداد لغو شده است</h4>
            <p className="text-xs text-text-secondary leading-6">
              سوابق قرارداد حفظ شده‌اند و این قرارداد فقط به‌صورت تاریخی قابل مشاهده است.
            </p>
          </div>
        </div>
      )}

      {!isCancelled && daysLeft === 0 && subscription.status !== 'expired' && (
        <div className="bg-danger/10 border border-danger/30 rounded-2xl p-4 flex items-start gap-3">
          <AlertTriangle size={20} className="text-danger flex-shrink-0 mt-0.5" />
          <div>
            <h4 className="text-sm font-semibold text-danger mb-1">امروز آخرین روز قرارداد است</h4>
            <p className="text-xs text-text-secondary leading-6">از فردا این قرارداد منقضی می‌شود.</p>
          </div>
        </div>
      )}

      {!isCancelled && subscription.is_expiring_soon && daysLeft > 0 && (
        <div className="bg-warning/10 border border-warning/30 rounded-2xl p-4 flex items-start gap-3">
          <AlertTriangle size={20} className="text-warning flex-shrink-0 mt-0.5" />
          <div>
            <h4 className="text-sm font-semibold text-warning mb-1">قرارداد به‌زودی منقضی می‌شود</h4>
            <p className="text-xs text-text-secondary leading-6">{daysLeft} روز تا پایان قرارداد مانده است.</p>
          </div>
        </div>
      )}

      {subscription.status === 'expired' && !isCancelled && (
        <div className="bg-muted/10 border border-border-base rounded-2xl p-4 flex items-start gap-3">
          <AlertTriangle size={20} className="text-text-muted flex-shrink-0 mt-0.5" />
          <div>
            <h4 className="text-sm font-semibold text-text-muted mb-1">این قرارداد منقضی شده است</h4>
            <p className="text-xs text-text-secondary leading-6">{Math.abs(daysLeft)} روز از انقضا گذشته است.</p>
          </div>
        </div>
      )}

      {/* ═══ بخش مستقل مشتری ═══ */}
      <section className="rounded-2xl border border-border-base bg-bg-elevated overflow-hidden">
        <div className="p-5 border-b border-border-base">
          <div className="flex items-start justify-between gap-4">
            <div className="flex items-center gap-3">
              <div className="w-11 h-11 rounded-xl bg-brand-500/10 theme-icon-surface flex items-center justify-center">
                {isOrg ? <Building2 size={21} className="text-brand-400" /> : <UserIcon size={21} className="text-brand-400" />}
              </div>
              <div>
                <div className="text-[11px] text-text-muted mb-1">مشتری</div>
                <h2 className="text-lg font-semibold text-text-primary">{customerName}</h2>
                <p className="text-xs text-text-muted mt-1">{customerMeta || (isOrg ? 'اطلاعات سازمان' : 'حساب مشتری شخصی')}</p>
              </div>
            </div>
            <span className={isOrg ? 'subscriptions-customer-type-badge' : undefined}>
              <Badge variant={isOrg ? 'brand' : 'info'}>{isOrg ? 'سازمان' : 'شخص'}</Badge>
            </span>
          </div>
        </div>

        <div className="p-5">
          {isOrg ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
              <DetailItem icon={Building2} label="نام سازمان" value={subscription.organization_name} />
              <DetailItem icon={Hash} label="کد سازمان" value={subscription.organization_code} mono />
              <DetailItem icon={Phone} label="تلفن" value={toPersianDigits(subscription.organization_phone)} mono />
              <DetailItem icon={Hash} label="شماره ثبت" value={subscription.organization_registration_number} mono />
              <DetailItem icon={MapPin} label="آدرس" value={subscription.organization_address} />
            </div>
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
              <DetailItem icon={UserIcon} label="نام و نام خانوادگی" value={subscription.user_name} />
              <DetailItem icon={Phone} label="موبایل" value={toPersianDigits(subscription.user_mobile)} mono />
              <DetailItem icon={Hash} label="کد ملی" value={subscription.user_national_id} mono />
              <DetailItem icon={MapPin} label="آدرس" value={subscription.user_address} />
            </div>
          )}
        </div>
      </section>

      {/* ═══ قرارداد ═══ */}
      <section className="rounded-2xl border border-border-base bg-bg-elevated overflow-hidden">
        <div className="p-5 border-b border-border-base">
          <div className="flex items-start justify-between gap-4 flex-wrap">
            <div>
              <div className="text-[11px] text-text-muted mb-1">قرارداد</div>
              <div className="flex items-center gap-2 flex-wrap">
                <h2 className="text-lg font-semibold font-mono text-text-primary">{toPersianDigits(subscription.contract_number)}</h2>
                <Badge variant={st.variant}>{st.label}</Badge>
              </div>
              <p className="text-xs text-text-muted mt-1">تمام اطلاعات، دستگاه‌ها، پرداخت‌ها و تاریخچه مربوط به همین قرارداد در این بخش قرار دارد.</p>
            </div>
            <div className="text-left">
              <div className="text-[10px] text-text-muted">مبلغ قرارداد</div>
              <div className="text-base font-bold text-brand-400 mt-1">
                {Number(subscription.price || 0).toLocaleString('fa-IR')} ریال
              </div>
            </div>
          </div>
        </div>

        <div className="p-5">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <div className="p-4 rounded-xl bg-bg-base border border-border-base">
              <div className="text-[10px] text-text-muted mb-1">شروع قرارداد</div>
              <div className="text-sm font-medium text-text-primary">{toPersianDigits(toJalali(subscription.start_date))}</div>
            </div>
            <div className="p-4 rounded-xl bg-bg-base border border-border-base">
              <div className="text-[10px] text-text-muted mb-1">پایان فعلی قرارداد</div>
              <div className="text-sm font-medium text-brand-400">{toPersianDigits(toJalali(subscription.end_date))}</div>
            </div>
            <div className="p-4 rounded-xl bg-bg-base border border-border-base">
              <div className="text-[10px] text-text-muted mb-1">زمان باقی‌مانده</div>
              <div className={`text-sm font-medium ${daysLeft < 0 ? 'text-danger' : daysLeft <= 30 ? 'text-warning' : 'text-text-primary'}`}>
                {daysLeft < 0 ? `منقضی · ${Math.abs(daysLeft)} روز` : `${daysLeft} روز`}
              </div>
            </div>
            <div className="p-4 rounded-xl bg-bg-base border border-border-base">
              <div className="text-[10px] text-text-muted mb-1">دستگاه‌های فعال قرارداد</div>
              <div className="text-sm font-medium text-text-primary">{subscription.active_device_count ?? 0} دستگاه</div>
            </div>
          </div>

          <div className="mt-4 grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3">
            <div className="p-4 rounded-xl bg-bg-base border border-border-base">
              <div className="text-[10px] text-text-muted mb-1">مبلغ کل قرارداد</div>
              <div className="text-sm font-semibold text-text-primary">{Number(subscription.price || 0).toLocaleString('fa-IR')} ریال</div>
            </div>
            <div className="p-4 rounded-xl bg-bg-base border border-border-base">
              <div className="text-[10px] text-text-muted mb-1">مجموع دریافتی واقعی</div>
              <div className="text-sm font-semibold text-brand-400">{Number(subscription.paid_payment_amount || 0).toLocaleString('fa-IR')} ریال</div>
            </div>
            <div className="p-4 rounded-xl bg-bg-base border border-border-base">
              <div className="text-[10px] text-text-muted mb-1">مانده اقساط سررسیدشده</div>
              <div className="text-sm font-semibold text-warning">{Number(subscription.overdue_balance || 0).toLocaleString('fa-IR')} ریال</div>
            </div>
            <div className="p-4 rounded-xl bg-bg-base border border-border-base">
              <div className="text-[10px] text-text-muted mb-1">مانده کل قرارداد</div>
              <div className="text-sm font-semibold text-warning">{Number(subscription.outstanding_payment_amount || 0).toLocaleString('fa-IR')} ریال</div>
            </div>
            <div className="p-4 rounded-xl bg-bg-base border border-border-base">
              <div className="text-[10px] text-text-muted mb-1">مانده اقساط آینده</div>
              <div className="text-sm font-semibold text-text-primary">{Number(subscription.future_due_balance || 0).toLocaleString('fa-IR')} ریال</div>
            </div>
            <div className="p-4 rounded-xl bg-bg-base border border-border-base">
              <div className="text-[10px] text-text-muted mb-1">اعتبار تخصیص‌نیافته مشتری</div>
              <div className="text-sm font-semibold text-text-primary">{Number(subscription.unallocated_credit || 0).toLocaleString('fa-IR')} ریال</div>
            </div>
          </div>

          {subscription.notes && (
            <div className="mt-4 p-4 rounded-xl bg-bg-base border border-border-base">
              <div className="text-[10px] text-text-muted mb-1">یادداشت قرارداد</div>
              <p className="text-xs text-text-secondary leading-6">{subscription.notes}</p>
            </div>
          )}
        </div>
      </section>

      {/* ═══ دستگاه‌های قرارداد ═══ */}
      <section className={sectionClass}>
        <div className="px-5 py-4 border-b border-border-base flex items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-text-primary">دستگاه‌های قرارداد</h3>
            <p className="text-[11px] text-text-muted mt-1">{subscription.devices?.length || 0} دستگاه تخصیص‌یافته به این قرارداد</p>
          </div>
          {canAddDevices && (
            <Button
              type="button"
              size="sm"
              variant="secondary"
              icon={Plus}
              onClick={() => {
                setDeviceForm({ device_ids: [], start_date: subscription.start_date, end_date: subscription.end_date });
                setActionError('');
                setDeviceModalOpen(true);
              }}
            >
              افزودن دستگاه
            </Button>
          )}
        </div>
        {(!subscription.devices || subscription.devices.length === 0) ? (
          <div className="py-10 text-center">
            <Package size={30} className="text-text-muted mx-auto mb-2" />
            <p className="text-xs text-text-muted">هنوز دستگاهی به این قرارداد تخصیص داده نشده است.</p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border-base bg-bg-base/50">
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">IMEI</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">مدل</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">SIM</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">خودرو</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">شروع</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">پایان</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">وضعیت</th>
                  <th className="w-12"></th>
                </tr>
              </thead>
              <tbody>
                {subscription.devices.map((d) => (
                  <tr key={d.id} className="border-b border-border-base last:border-0 hover:bg-bg-hover transition-colors">
                    <td data-latin-digits="true" className="py-3 px-4 font-mono text-text-primary text-xs">{d.device_imei}</td>
                    <td className="py-3 px-4 text-text-secondary text-xs">{d.device_model || '—'}</td>
                    <td data-latin-digits="true" className="py-3 px-4 text-text-secondary font-mono text-xs">{d.device_sim || '—'}</td>
                    <td data-latin-digits="true" className="py-3 px-4 text-text-secondary font-mono text-xs">{d.vehicle_plate || '—'}</td>
                    <td className="py-3 px-4 text-text-secondary font-mono text-xs">{toJalali(d.start_date)}</td>
                    <td className="py-3 px-4 text-text-secondary font-mono text-xs">{toJalali(d.end_date)}</td>
                    <td className="py-3 px-4">
                      {(() => {
                        const deviceStatus = getContractDeviceStatus(d, isSiteAdmin);
                        const relation = d.replacement_relation;
                        const relatedDevice = relation?.related_device_id
                          ? 'IMEI: ' + (relation.related_device_imei || '—') +
                            ' | مدل: ' + (relation.related_device_model || '—') +
                            ' | SIM: ' + (relation.related_device_sim || '—') +
                            ' | وضعیت: ' + (relation.related_device_status_display || '—')
                          : '';

                        return (
                          <div className="flex flex-wrap items-center gap-1.5">
                            {relation?.related_device_id && isSiteAdmin ? (
                              <button
                                type="button"
                                onClick={() => openDeviceHistory(relation.related_device_id)}
                                title={'مشاهده دستگاه مرتبط — ' + relatedDevice}
                                className="inline-flex items-center rounded-full focus:outline-none focus:ring-2 focus:ring-brand-400/40"
                              >
                                <Badge variant={deviceStatus.relationVariant}>{deviceStatus.relationLabel}</Badge>
                              </button>
                            ) : (
                              <Badge variant={deviceStatus.relationVariant}>{deviceStatus.relationLabel}</Badge>
                            )}

                            {deviceStatus.showManagementStatus && deviceStatus.management && (
                              <Badge variant={deviceStatus.management.variant}>
                                {deviceStatus.management.label}
                              </Badge>
                            )}
                          </div>
                        );
                      })()}
                    </td>
                    <td className="py-3 px-2">
                      {isSiteAdmin && <ActionMenu
                        items={[
                          {
                            label: 'تاریخچه و رویدادها',
                            icon: History,
                            onClick: () => openDeviceHistory(d.device),
                          },
                          ...(canEditContract ? [
                            {
                              label: 'خروج از قرارداد',
                              icon: Unlink,
                              variant: 'danger',
                              onClick: () => openEditModal(d.id),
                            },
                          ] : []),
                          ...(isSiteAdmin ? [
                            {
                              label: 'ویرایش',
                              icon: Pencil,
                              onClick: () => openDeviceEdit(d.device),
                            },
                          ] : []),
                        ]}
                      />}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {(subscription.installment_plan || (canManageContract)) && (
        <section className={sectionClass}>
          <div className="px-5 py-4 border-b border-border-base flex items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-semibold text-text-primary">برنامه اقساط قرارداد</h3>
              {subscription.installment_plan && (
                <p className="text-[11px] text-text-muted mt-1">
                  نسخه {subscription.installment_plan.version} · هر {subscription.installment_plan.interval_months} ماه · {subscription.installment_plan.calculation_mode === 'equal' ? 'اقساط مساوی' : 'مبالغ دلخواه'}
                </p>
              )}
            </div>
            {canManageContract && (
              <Button size="sm" variant="secondary" onClick={openPlanRevisionModal}>
                {subscription.installment_plan ? 'بازتنظیم اقساط' : 'ایجاد برنامه اقساط'}
              </Button>
            )}
          </div>
          {subscription.installment_plan ? (
            <>
            <div className="overflow-x-auto">
            <table className="w-full text-right">
              <thead className="bg-bg-base text-[10px] text-text-muted">
                <tr>
                  <th className="px-4 py-3">قسط</th>
                  <th className="px-4 py-3">سررسید</th>
                  <th className="px-4 py-3">مبلغ</th>
                  <th className="px-4 py-3">پرداخت‌شده</th>
                  <th className="px-4 py-3">مانده</th>
                </tr>
              </thead>
              <tbody>
                {subscription.installment_plan.installments.filter((item) => item.status === 'active').map((item) => (
                  <tr key={item.id} className="border-t border-border-base text-xs">
                    <td className="px-4 py-3 font-mono">{item.number}</td>
                    <td className="px-4 py-3 font-mono">{toPersianDigits(toJalali(item.due_date))}</td>
                    <td className="px-4 py-3 font-mono">{Number(item.amount).toLocaleString('fa-IR')} ریال</td>
                    <td className="px-4 py-3 font-mono">{Number(item.paid_amount).toLocaleString('fa-IR')} ریال</td>
                    <td className="px-4 py-3 font-mono">{Number(item.remaining_amount).toLocaleString('fa-IR')} ریال</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {subscription.installment_plan_history?.filter((plan) => plan.status !== 'active').length > 0 && (
            <div className="px-5 py-3 border-t border-border-base space-y-2">
              <div className="text-[10px] font-medium text-text-muted">نسخه‌های قبلی برنامه اقساط</div>
              {subscription.installment_plan_history.filter((plan) => plan.status !== 'active').map((plan) => (
                <div key={plan.id} className="flex items-center justify-between text-[11px] text-text-muted">
                  <span>نسخه {plan.version} · {plan.installment_count} قسط · {plan.interval_months} ماه فاصله</span>
                  <span className="font-mono">{Number(plan.scheduled_amount).toLocaleString('fa-IR')} ریال</span>
                </div>
              ))}
            </div>
          )}
            </>
          ) : (
            <div className="px-5 py-8 text-center text-xs text-text-muted">برای این قرارداد هنوز برنامه اقساطی ثبت نشده است.</div>
          )}
        </section>
      )}

      {/* ═══ پرداخت‌های قرارداد ═══ */}
      <section className={sectionClass}>
        <div className="px-5 py-4 border-b border-border-base flex items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-text-primary">پرداخت‌های قرارداد</h3>
            <p className="text-[11px] text-text-muted mt-1">{subscription.payments?.length || 0} دریافتی ثبت‌شده</p>
          </div>
          {canManageContract && (
            <Button
              size="sm"
              icon={Plus}
              onClick={() => {
                setPaymentForm({
                  amount: '',
                  payment_date: todayGregorian(),
                                description: '',
                  allocation_mode: 'automatic',
                  allocations: {},
                });
                setActionError('');
                setPaymentModalOpen(true);
              }}
            >
              ثبت دریافتی
            </Button>
          )}
        </div>
        {(!subscription.payments || subscription.payments.length === 0) ? (
          <div className="py-10 text-center">
            <CreditCard size={30} className="text-text-muted mx-auto mb-2" />
            <p className="text-xs text-text-muted">هنوز پرداختی برای این قرارداد ثبت نشده است.</p>
          </div>
        ) : (
          <div className="p-4 space-y-2">
            {subscription.payments.map((p) => {
              return (
                <div key={p.id} className="flex items-center justify-between gap-4 p-3.5 bg-bg-base border border-border-base rounded-xl">
                  <div className="flex items-center gap-4 min-w-0 flex-wrap">
                    <span className="text-sm font-medium text-text-primary">مبلغ اصلی: {Number(p.amount).toLocaleString('fa-IR')} ریال</span>
                    <span className="text-xs text-text-muted">دریافت: {toPersianDigits(toJalali(p.payment_date))}</span>
                    {p.description && <span className="text-xs text-text-muted truncate">{p.description}</span>}
                    {(p.reversals || []).length > 0 && (
                      <span className="text-[10px] text-danger">برگشت‌شده: {(p.reversals || []).reduce((sum, item) => sum + Number(item.amount || 0), 0).toLocaleString('fa-IR')} ریال</span>
                    )}
                    <span className="text-[10px] text-success">دریافتی مؤثر: {Math.max(Number(p.amount) - (p.reversals || []).reduce((sum, item) => sum + Number(item.amount || 0), 0), 0).toLocaleString('fa-IR')} ریال</span>
                    {Number(p.unallocated_amount || 0) > 0 && (
                      <span className="text-[10px] text-warning">اعتبار باقی‌مانده: {Number(p.unallocated_amount).toLocaleString('fa-IR')} ریال</span>
                    )}
                    {(p.reversals || []).map((item) => (
                      <span key={item.id} className="w-full text-[10px] text-text-muted">
                        برگشت {Number(item.amount).toLocaleString('fa-IR')} ریال · {item.reason} · {item.performed_by_name}
                      </span>
                    ))}
                  </div>
                  <div className="flex items-center gap-3 flex-shrink-0">
                    {canManageContract && Number(p.unallocated_amount || 0) > 0 && subscription.installment_plan && (
                      <Button size="sm" variant="secondary" onClick={() => openAllocationModal(p)}>
                        تخصیص اعتبار
                      </Button>
                    )}
                    {canManageContract && Number(p.amount || 0) > (p.reversals || []).reduce((sum, item) => sum + Number(item.amount || 0), 0) && (
                      <Button size="sm" variant="danger" onClick={() => openPaymentReversalModal(p)}>
                        برگشت / اصلاح
                      </Button>
                    )}
                  </div>
                </div>
              );
            })}
            <div className="flex items-center justify-between p-4 rounded-xl bg-brand-500/10 border border-brand-500/30">
              <span className="text-sm text-text-secondary">مجموع دریافتی‌های ثبت‌شده</span>
              <span className="text-base font-bold text-brand-400">{totalPayments.toLocaleString('fa-IR')} ریال</span>
            </div>
          </div>
        )}
      </section>

      {/* ═══ تاریخچه قرارداد ═══ */}
      {subscription.operations && subscription.operations.length > 0 && (
        <section className={sectionClass}>
          <div className="px-5 py-4 border-b border-border-base">
            <h3 className="text-sm font-semibold text-text-primary">تاریخچه قرارداد</h3>
            <p className="text-[11px] text-text-muted mt-1">{subscription.operations.length} عملیات ثبت‌شده روی این قرارداد</p>
          </div>

          <div className="p-4 space-y-3">
            {subscription.operations.map((operation) => {
              const hasDateChange =
                operation.old_start_date !== operation.new_start_date ||
                operation.old_end_date !== operation.new_end_date;
              const hasStatusChange =
                operation.old_status !== operation.new_status &&
                (operation.old_status || operation.new_status);
              const addedDevices = operation.added_devices || [];
              const removedDevices = operation.removed_devices || [];
              const payments = operation.payments || [];
              const changes = operation.changes || [];
              const associationSnapshot = operation.association_snapshot || [];

              return (
                <details key={operation.id} className="group border border-border-base rounded-xl bg-bg-base overflow-hidden">
                  <summary className="list-none cursor-pointer px-4 py-3.5 flex items-center justify-between gap-4 hover:bg-bg-hover transition-colors">
                    <div className="flex items-center gap-3 min-w-0">
                      <div className="w-9 h-9 rounded-lg bg-brand-500/10 theme-icon-surface flex items-center justify-center flex-shrink-0">
                        <History size={16} className="text-brand-400" />
                      </div>
                      <div className="min-w-0">
                        <div className="text-xs font-medium text-text-primary">
                          {operation.operation_type_display || operation.operation_type}
                        </div>
                        <div className="text-[10px] text-text-muted mt-0.5">
                          {operation.performed_at ? formatOperationDateTime(operation.performed_at) : '—'}
                          {operation.performed_by_name ? ` · توسط ${operation.performed_by_name}` : ''}
                        </div>
                      </div>
                    </div>
                    <span className="text-text-muted text-xs group-open:rotate-180 transition-transform">⌄</span>
                  </summary>

                  <div className="px-4 pb-4 space-y-4 border-t border-border-base">
                    {hasDateChange && (
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-4">
                        {operation.old_start_date !== operation.new_start_date && (
                          <div className="p-3 rounded-xl border border-border-base bg-bg-elevated">
                            <div className="text-[10px] text-text-muted mb-2">تغییر تاریخ شروع قرارداد</div>
                            <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-2">
                              <div>
                                <div className="text-[9px] text-text-muted">قبل</div>
                                <div className="text-xs font-mono text-text-secondary">{toJalali(operation.old_start_date) || '—'}</div>
                              </div>
                              <ArrowRight size={14} className="text-brand-400 rotate-180" />
                              <div className="text-left">
                                <div className="text-[9px] text-text-muted">بعد</div>
                                <div className="text-xs font-mono font-medium text-brand-400">{toJalali(operation.new_start_date) || '—'}</div>
                              </div>
                            </div>
                          </div>
                        )}

                        {operation.old_end_date !== operation.new_end_date && (
                          <div className="p-3 rounded-xl border border-border-base bg-bg-elevated">
                            <div className="text-[10px] text-text-muted mb-2">تغییر تاریخ پایان قرارداد</div>
                            <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-2">
                              <div>
                                <div className="text-[9px] text-text-muted">قبل</div>
                                <div className="text-xs font-mono text-text-secondary">{toJalali(operation.old_end_date) || '—'}</div>
                              </div>
                              <ArrowRight size={14} className="text-brand-400 rotate-180" />
                              <div className="text-left">
                                <div className="text-[9px] text-text-muted">بعد</div>
                                <div className="text-xs font-mono font-medium text-brand-400">{toJalali(operation.new_end_date) || '—'}</div>
                              </div>
                            </div>
                          </div>
                        )}
                      </div>
                    )}

                    {hasStatusChange && (
                      <div className="p-3 rounded-xl border border-border-base bg-bg-elevated">
                        <div className="text-[10px] text-text-muted mb-2">تغییر وضعیت قرارداد</div>
                        <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-2">
                          <div className="text-xs text-text-secondary">{statusMap[operation.old_status]?.label || operation.old_status || '—'}</div>
                          <ArrowRight size={14} className="text-brand-400 rotate-180" />
                          <div className="text-xs font-medium text-brand-400 text-left">{statusMap[operation.new_status]?.label || operation.new_status || '—'}</div>
                        </div>
                      </div>
                    )}

                    {changes.length > 0 && (
                      <div className="pt-1">
                        <div className="text-[10px] font-medium text-text-muted mb-2">تغییرات اطلاعات</div>
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                          {changes.map((change) => {
                            const changeInfo = getChangeDisplay(change);
                            return (
                              <div key={change.id} className="rounded-xl border border-border-base bg-bg-elevated p-3.5">
                                <div className="flex items-center gap-2 mb-3">
                                  <div className="w-7 h-7 rounded-lg bg-brand-500/10 theme-icon-surface flex items-center justify-center flex-shrink-0">
                                    <Pencil size={13} className="text-brand-400" />
                                  </div>
                                  <div className="min-w-0">
                                    <div className="text-xs font-medium text-text-primary">{changeInfo.label}</div>
                                    <div className="text-[9px] text-text-muted">{changeInfo.entityLabel}</div>
                                  </div>
                                </div>
                                <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-2">
                                  <div className="min-w-0">
                                    <div className="text-[9px] text-text-muted mb-1">قبل</div>
                                    <div className="text-xs text-text-secondary break-words">{changeInfo.oldValue}</div>
                                  </div>
                                  <ArrowRight size={14} className="text-brand-400 rotate-180 flex-shrink-0" />
                                  <div className="min-w-0 text-left">
                                    <div className="text-[9px] text-text-muted mb-1">بعد</div>
                                    <div className="text-xs font-medium text-brand-400 break-words">{changeInfo.newValue}</div>
                                  </div>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    {associationSnapshot.length > 0 && (
                      <div>
                        <div className="text-[10px] font-medium text-text-muted mb-2">تصویر ارتباط دستگاه‌ها در زمان پایان قرارداد قبلی</div>
                        <div className="space-y-2">
                          {associationSnapshot.map((item) => (
                            <div key={item.device_id} className="p-3 rounded-xl border border-border-base bg-bg-elevated">
                              <div data-latin-digits="true" className="text-xs font-mono text-text-primary">{item.device_imei || 'دستگاه بدون دسترسی'}</div>
                              <div className="text-[10px] text-text-muted mt-1">
                                {item.device_model || 'بدون مدل'} · شعبه: {item.branch_name || '—'} · خودرو: <span data-latin-digits="true">{item.vehicle_plate || '—'}</span>
                              </div>
                              <div className="text-[10px] text-text-muted mt-1">
                                بازه اتصال: {toJalali(item.device_start_date)} تا {toJalali(item.device_end_date)} · تاریخ تصویر: {toJalali(item.as_of)}
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                    {addedDevices.length > 0 && (
                      <div>
                        <div className="text-[10px] font-medium text-text-muted mb-2">دستگاه‌های اضافه‌شده</div>
                        <div className="space-y-2">
                          {addedDevices.map((device) => (
                            <div key={device.id} className="flex items-center gap-3 p-3 rounded-xl border border-border-base bg-bg-elevated">
                              <Package size={16} className="text-brand-400 flex-shrink-0" />
                              <div className="flex-1 min-w-0">
                                <div data-latin-digits="true" className="text-xs font-mono text-text-primary">{device.device_imei || '—'}</div>
                                <div className="text-[10px] text-text-muted mt-1">
                                  {device.device_model || 'بدون مدل'} · شروع {toJalali(device.start_date)} · پایان {toJalali(device.end_date)}
                                </div>
                              </div>
                              <Badge variant="success">اضافه شد</Badge>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                    {removedDevices.length > 0 && (
                      <div>
                        <div className="text-[10px] font-medium text-text-muted mb-2">دستگاه‌های خارج‌شده از قرارداد</div>
                        <div className="space-y-2">
                          {removedDevices.map((device) => (
                            <div key={device.id} className="flex items-center gap-3 p-3 rounded-xl border border-danger/20 bg-danger/5">
                              <Trash2 size={16} className="text-danger flex-shrink-0" />
                              <div className="flex-1 min-w-0">
                                <div data-latin-digits="true" className="text-xs font-mono text-text-primary">{device.device_imei || '—'}</div>
                                <div className="text-[10px] text-text-muted mt-1">
                                  {device.device_model || 'بدون مدل'} · شروع {toJalali(device.start_date)} · پایان {toJalali(device.end_date)}
                                </div>
                              </div>
                              <Badge variant="danger">خارج شد</Badge>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                    {payments.length > 0 && (
                      <div>
                        <div className="text-[10px] font-medium text-text-muted mb-2">پرداخت‌های این عملیات</div>
                        <div className="space-y-2">
                          {payments.map((payment) => (
                            <div key={payment.id} className="flex items-center gap-3 p-3 rounded-xl border border-border-base bg-bg-elevated">
                              <CreditCard size={16} className="text-brand-400 flex-shrink-0" />
                              <div className="flex-1 min-w-0">
                                <div className="text-xs font-mono font-medium text-text-primary">
                                  {Number(payment.amount || 0).toLocaleString('fa-IR')} ریال
                                </div>
                                <div className="text-[10px] text-text-muted mt-1">
                                  {toJalali(payment.payment_date)}
                                  {payment.description ? ` · ${payment.description}` : ''}
                                </div>
                              </div>
                              <Badge variant="success">ثبت شد</Badge>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                    {operation.notes && (
                      <div className="p-3 rounded-xl bg-bg-elevated border border-border-base">
                        <div className="text-[10px] text-text-muted mb-1">یادداشت عملیات</div>
                        <div className="text-xs text-text-secondary leading-6">{operation.notes}</div>
                      </div>
                    )}

                    {!hasDateChange && !hasStatusChange && changes.length === 0 && addedDevices.length === 0 && removedDevices.length === 0 && payments.length === 0 && !operation.notes && (
                      <div className="pt-4 text-xs text-text-muted">
                        جزئیات اضافه‌ای برای این عملیات ثبت نشده است.
                      </div>
                    )}
                  </div>
                </details>
              );
            })}
          </div>
        </section>
      )}

      {isSiteAdmin && <DeviceHistoryModalHost
        deviceHistoryId={deviceHistoryId}
        onClose={() => setDeviceHistoryId(null)}
        onOperationSaved={refetch}
      />}

      {/* ═══ مودال ویرایش قرارداد ═══ */}
      <Modal
        open={editModalOpen}
        onClose={() => setEditModalOpen(false)}
        title="ویرایش قرارداد"
        size="xl"
        footer={
          <>
            <Button variant="secondary" onClick={() => setEditModalOpen(false)} disabled={saving}>انصراف</Button>
            <Button type="submit" form="edit-form" disabled={saving || editCustomerLoading || editCustomerLoadFailed}>
              {saving ? 'در حال ذخیره...' : 'ذخیره تغییرات'}
            </Button>
          </>
        }
      >
        <Form id="edit-form" onSubmit={handleModify} className="space-y-4 pl-1">
          {actionError && <div className="bg-danger/10 border border-danger/30 rounded-field p-3"><p className="text-xs text-danger whitespace-pre-line">{actionError}</p></div>}

          <div className="border border-border-base rounded-card p-4 space-y-4">
            <h3 className="text-sm font-semibold text-text-primary">اطلاعات قرارداد</h3>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <JalaliDatePicker
                label="تاریخ شروع قرارداد"
                value={editForm.start_date}
                onChange={(val) => {
                  const nextEnd = editForm.end_date && val && editForm.end_date < val ? '' : editForm.end_date;
                  setEditNewDevice((prev) => (
                    prev.start_date === editForm.start_date && prev.end_date === editForm.end_date
                      ? { ...prev, start_date: val, end_date: nextEnd }
                      : prev
                  ));
                  setEditForm((prev) => ({ ...prev, start_date: val, end_date: nextEnd }));
                }}
                required
              />
              <JalaliDatePicker
                label="تاریخ پایان قرارداد"
                value={editForm.end_date}
                minDate={editForm.start_date}
                onChange={(val) => {
                  setEditNewDevice((prev) => (
                    prev.start_date === editForm.start_date && prev.end_date === editForm.end_date
                      ? { ...prev, end_date: val }
                      : prev
                  ));
                  setEditForm((prev) => ({ ...prev, end_date: val }));
                }}
                required
              />
            </div>
            <Input label="یادداشت قرارداد" value={editForm.notes} onChange={(e) => setEditForm({...editForm, notes: e.target.value})} />
          </div>

          <div className="border border-border-base rounded-card p-4 space-y-4">
            <h3 className="text-sm font-semibold text-text-primary">اطلاعات مشتری</h3>
            {isOrg ? (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <Input label="نام سازمان" value={editCustomer.name || ''} onChange={(e) => setEditCustomer({...editCustomer,name:e.target.value})} />
                <Input label="کد سازمان" value={editCustomer.code || ''} onChange={(e) => setEditCustomer({...editCustomer,code:e.target.value})} />
                <Input label="شماره ثبت" value={editCustomer.registration_number || ''} onChange={(e) => setEditCustomer({...editCustomer,registration_number:e.target.value})} />
                <Input label="کد اقتصادی" value={editCustomer.economy_code || ''} onChange={(e) => setEditCustomer({...editCustomer,economy_code:e.target.value})} />
                <Input label="تلفن" value={editCustomer.phone || ''} onChange={(e) => setEditCustomer({...editCustomer,phone:e.target.value})} />
                <Input label="ایمیل" value={editCustomer.email || ''} onChange={(e) => setEditCustomer({...editCustomer,email:e.target.value})} />
                <Input label="آدرس" value={editCustomer.address || ''} onChange={(e) => setEditCustomer({...editCustomer,address:e.target.value})} />
                <Input label="وبسایت" value={editCustomer.website || ''} onChange={(e) => setEditCustomer({...editCustomer,website:e.target.value})} />
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <Input label="نام" value={editCustomer.first_name || ''} onChange={(e) => setEditCustomer({...editCustomer,first_name:e.target.value})} />
                <Input label="نام خانوادگی" value={editCustomer.last_name || ''} onChange={(e) => setEditCustomer({...editCustomer,last_name:e.target.value})} />
                <Input label="موبایل" value={editCustomer.mobile || ''} onChange={(e) => setEditCustomer({...editCustomer,mobile:e.target.value})} />
                <Input label="کد ملی" value={editCustomer.national_id || ''} onChange={(e) => setEditCustomer({...editCustomer,national_id:e.target.value})} />
                <Input label="آدرس" value={editCustomer.address || ''} onChange={(e) => setEditCustomer({...editCustomer,address:e.target.value})} />
              </div>
            )}
          </div>

          <div className="border border-border-base rounded-card p-4 space-y-4">
            <div className="flex items-center justify-between gap-3">
              <h3 className="text-sm font-semibold text-text-primary">دستگاه‌های قرارداد</h3>
              {canAddDevices && (
                <Button type="button" size="sm" variant="secondary" icon={Plus} onClick={() => setEditDevicePickerModalOpen(true)}>
                  افزودن دستگاه جدید
                </Button>
              )}
            </div>
            {(subscription.devices || []).map((d) => {
              const marked = editForm.remove_device_ids.includes(d.id);
              return <label key={d.id} className={`flex items-center gap-3 p-3 rounded-field border ${marked ? 'border-danger/40 bg-danger/5' : 'border-border-base bg-bg-base'} cursor-pointer`}>
                <input type="checkbox" checked={marked} onChange={() => toggleEditDeviceRemoval(d.id)} className="accent-danger" />
                <div className="flex-1"><div data-latin-digits="true" className="text-xs font-mono">{d.device_imei}</div><div className="text-[10px] text-text-muted">شروع {toJalali(d.start_date)} · پایان {toJalali(d.end_date)}</div></div>
                <span className={`text-[10px] ${marked ? 'text-danger' : 'text-text-muted'}`}>{marked ? 'از قرارداد خارج می‌شود' : 'باقی می‌ماند'}</span>
              </label>;
            })}
            {editForm.add_devices.map((item,index) => {
              const marked = editForm.remove_added_device_indices.includes(index);
              return (
                <label key={`${item.device_id}-${index}`} className={`flex items-center gap-3 p-3 rounded-field border ${marked ? 'border-danger/40 bg-danger/5' : 'border-border-base bg-bg-base'} cursor-pointer`}>
                  <input
                    type="checkbox"
                    checked={marked}
                    onChange={() => setEditForm((prev) => ({
                      ...prev,
                      remove_added_device_indices: prev.remove_added_device_indices.includes(index)
                        ? prev.remove_added_device_indices.filter((i) => i !== index)
                        : [...prev.remove_added_device_indices, index],
                    }))}
                    className="accent-danger"
                  />
                  <div className="flex-1 text-xs font-mono">
                    <div data-latin-digits="true">{(warehouseDevices || []).find((d) => Number(d.id) === Number(item.device_id))?.imei || item.device_id}</div>
                    <div className="text-[10px] text-text-muted">شروع {toJalali(item.start_date)} · پایان {toJalali(item.end_date)}</div>
                  </div>
                  <span className={`text-[10px] ${marked ? 'text-danger' : 'text-text-muted'}`}>
                    {marked ? 'از قرارداد خارج می‌شود' : 'باقی می‌ماند'}
                  </span>
                </label>
              );
            })}
          </div>

          <div className="border border-border-base rounded-card p-4 space-y-4">
            <h3 className="text-sm font-semibold text-text-primary">سوابق پرداخت‌ها</h3>
            <p className="text-xs text-text-secondary leading-6">
              پرداخت‌های ثبت‌شده قابل ویرایش یا حذف نیستند. برای اصلاح مبلغ، ابتدا از بخش پرداخت‌ها عملیات برگشت با ذکر دلیل را ثبت کنید و سپس پرداخت صحیح را به‌صورت یک سابقه جدید وارد کنید.
            </p>
            {(subscription.payments || []).map((payment) => (
              <div key={payment.id} className="p-3 bg-bg-base border border-border-base rounded-field space-y-2">
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
                  <span className="font-semibold text-text-primary">{Number(payment.amount).toLocaleString('fa-IR')} ریال</span>
                  <span className="text-text-muted">{toPersianDigits(toJalali(payment.payment_date))}</span>
                  {payment.description && <span className="text-text-muted">{payment.description}</span>}
                </div>
                {(payment.reversals || []).map((reversal) => (
                  <p key={reversal.id} className="text-[11px] text-danger">
                    برگشت {Number(reversal.amount).toLocaleString('fa-IR')} ریال · {reversal.reason}
                  </p>
                ))}
              </div>
            ))}
            {(!subscription.payments || subscription.payments.length === 0) && <p className="text-xs text-text-muted">پرداختی برای این قرارداد ثبت نشده است.</p>}
          </div>
        </Form>
      </Modal>

      {/* ═══ مودال تمدید ═══ */}
      <Modal
        open={renewModalOpen}
        onClose={() => setRenewModalOpen(false)}
        title="تمدید قرارداد"
        size="xl"
        footer={
          <>
            <Button variant="secondary" onClick={() => setRenewModalOpen(false)} disabled={saving}>
              انصراف
            </Button>
            <Button type="submit" form="renew-form" disabled={saving || renewCustomerLoading || renewCustomerLoadFailed}>
              {saving ? 'در حال ذخیره...' : 'ثبت تمدید'}
            </Button>
          </>
        }
      >
        <Form id="renew-form" onSubmit={handleRenew} className="space-y-3 pl-1">
          {actionError && (
            <div className="bg-danger/10 border border-danger/30 rounded-field p-3">
              <p className="text-xs text-danger whitespace-pre-line">{actionError}</p>
            </div>
          )}

          <div className="border border-border-base rounded-card overflow-hidden">
            <button
              type="button"
              onClick={() => toggleRenewSection('info')}
              className="w-full flex items-center justify-between gap-4 p-4 text-right hover:bg-bg-hover transition-colors"
            >
              <div className="min-w-0">
                <h3 className="text-sm font-semibold text-text-primary">اطلاعات تمدید</h3>
                <p className="text-[11px] text-text-muted mt-1">تاریخ پایان قرارداد و توضیحات عملیات</p>
              </div>
              <span className="text-text-muted text-lg leading-none flex-shrink-0">{renewSections.info ? '−' : '+'}</span>
            </button>
            {renewSections.info && (
              <div className="px-4 pb-4 space-y-4">

            <JalaliDatePicker
              label="تاریخ پایان جدید"
              value={renewForm.new_end_date}
              onChange={(val) => {
                setRenewForm({ ...renewForm, new_end_date: val });
              }}
              minDate={nextGregorianDate(
                subscription.end_date && subscription.end_date > todayGregorian()
                  ? subscription.end_date
                  : todayGregorian()
              )}
              required
            />
            <Input
              label="یادداشت (اختیاری)"
              value={renewForm.notes}
              onChange={(e) => setRenewForm({ ...renewForm, notes: e.target.value })}
              placeholder="مثلاً تمدید یک‌ساله همراه با افزایش سرویس"
            />
          
              </div>
            )}
          </div>

          <div className="border border-border-base rounded-card overflow-hidden">
            <button
              type="button"
              onClick={() => toggleRenewSection('customer')}
              className="w-full flex items-center justify-between gap-4 p-4 text-right hover:bg-bg-hover transition-colors"
            >
              <div className="min-w-0">
                <h3 className="text-sm font-semibold text-text-primary">اطلاعات مشتری</h3>
                <p className="text-[11px] text-text-muted mt-1">هر تغییری که اینجا ثبت شود داخل تاریخچه همین عملیات ذخیره می‌شود.</p>
              </div>
              <span className="text-text-muted text-lg leading-none flex-shrink-0">{renewSections.customer ? '−' : '+'}</span>
            </button>
            {renewSections.customer && (
              <div className="px-4 pb-4 space-y-4">


            {renewCustomerLoading ? (
              <LoadingSpinner />
            ) : renewCustomerLoadFailed ? (
              <p className="text-sm text-danger">بارگذاری اطلاعات مشتری ناموفق بود. برای جلوگیری از پاک شدن اطلاعات قبلی، ثبت تمدید تا بارگذاری موفق غیرفعال است.</p>
            ) : isOrg ? (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <Input label="نام سازمان" value={renewCustomer.name || ''} onChange={(e) => setRenewCustomer({ ...renewCustomer, name: e.target.value })} />
                <Input label="کد سازمان" value={renewCustomer.code || ''} onChange={(e) => setRenewCustomer({ ...renewCustomer, code: e.target.value })} />
                <Input label="شماره ثبت" value={renewCustomer.registration_number || ''} onChange={(e) => setRenewCustomer({ ...renewCustomer, registration_number: e.target.value })} />
                <Input label="کد اقتصادی" value={renewCustomer.economy_code || ''} onChange={(e) => setRenewCustomer({ ...renewCustomer, economy_code: e.target.value })} />
                <Input label="تلفن" value={renewCustomer.phone || ''} onChange={(e) => setRenewCustomer({ ...renewCustomer, phone: e.target.value })} />
                <Input label="ایمیل" type="email" value={renewCustomer.email || ''} onChange={(e) => setRenewCustomer({ ...renewCustomer, email: e.target.value })} />
                <Input label="وبسایت" value={renewCustomer.website || ''} onChange={(e) => setRenewCustomer({ ...renewCustomer, website: e.target.value })} />
                <Input label="آدرس" value={renewCustomer.address || ''} onChange={(e) => setRenewCustomer({ ...renewCustomer, address: e.target.value })} />
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <Input label="نام" value={renewCustomer.first_name || ''} onChange={(e) => setRenewCustomer({ ...renewCustomer, first_name: e.target.value })} />
                <Input label="نام خانوادگی" value={renewCustomer.last_name || ''} onChange={(e) => setRenewCustomer({ ...renewCustomer, last_name: e.target.value })} />
                <Input label="موبایل" value={renewCustomer.mobile || ''} onChange={(e) => setRenewCustomer({ ...renewCustomer, mobile: e.target.value })} />
                <Input label="کد ملی" value={renewCustomer.national_id || ''} onChange={(e) => setRenewCustomer({ ...renewCustomer, national_id: e.target.value })} />
                <Input label="آدرس" value={renewCustomer.address || ''} onChange={(e) => setRenewCustomer({ ...renewCustomer, address: e.target.value })} />
              </div>
            )}
          
              </div>
            )}
          </div>

          <div className="border border-border-base rounded-card overflow-hidden">
            <button
              type="button"
              onClick={() => toggleRenewSection('payments')}
              className="w-full flex items-center justify-between gap-4 p-4 text-right hover:bg-bg-hover transition-colors"
            >
              <div className="min-w-0">
                <h3 className="text-sm font-semibold text-text-primary">پرداخت‌های این تمدید</h3>
                <p className="text-[11px] text-text-muted mt-1">تمام پرداخت‌های اضافه‌شده با همین عملیات تمدید مرتبط می‌شوند.</p>
              </div>
              <span className="text-text-muted text-lg leading-none flex-shrink-0">{renewSections.payments ? '−' : '+'}</span>
            </button>
            {renewSections.payments && (
              <div className="px-4 pb-4 space-y-4">


            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <Input
                type="number"
                label="مبلغ (ریال)"
                value={renewPaymentDraft.amount}
                onChange={(e) => setRenewPaymentDraft({ ...renewPaymentDraft, amount: e.target.value })}
                placeholder="مثلاً 50000000"
              />
              <JalaliDatePicker
                label="تاریخ واقعی دریافت وجه"
                value={renewPaymentDraft.payment_date}
                maxDate={todayGregorian()}
                onChange={(val) => setRenewPaymentDraft({ ...renewPaymentDraft, payment_date: val })}
              />
              <Input
                label="توضیحات پرداخت"
                value={renewPaymentDraft.description}
                onChange={(e) => setRenewPaymentDraft({ ...renewPaymentDraft, description: e.target.value })}
                placeholder="مثلاً پرداخت تمدید دو دستگاه"
              />
            </div>

            <Button type="button" size="sm" variant="secondary" icon={Plus} onClick={addRenewPayment}>
              افزودن پرداخت به تمدید
            </Button>

            {renewForm.payments.length > 0 && (
              <div className="space-y-2">
                {renewForm.payments.map((payment, index) => (
                  <div key={index} className="flex items-center gap-3 p-3 bg-bg-base border border-border-base rounded-field">
                    <div className="flex-1 min-w-0">
                      <div className="text-xs font-mono">{Number(payment.amount).toLocaleString('fa-IR')} ریال</div>
                      <div className="text-[10px] text-text-muted">
                        {toJalali(payment.payment_date)}
                        {payment.description ? ` · ${payment.description}` : ''}
                      </div>
                    </div>
                    <button
                      type="button"
                      className="p-1.5 text-text-muted hover:text-danger"
                      onClick={() => setRenewForm((prev) => ({
                        ...prev,
                        payments: prev.payments.filter((_, i) => i !== index),
                      }))}
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                ))}
              </div>
            )}
          
              </div>
            )}
          </div>

          <div className="text-[10px] text-text-muted leading-relaxed px-1">
            هر چیزی که در این فرم تغییر دهید در قالب یک <strong>عملیات تمدید</strong> ثبت می‌شود؛
            یعنی تاریخ، اطلاعات مشتری و پرداخت‌ها به یک رویداد واحد متصل خواهند بود؛ تغییرات دستگاه‌ها در تاریخچه عملیات مستقل ثبت می‌شوند.
          </div>
        </Form>
      </Modal>

      <Modal
        open={editDevicePickerModalOpen}
        onClose={() => setEditDevicePickerModalOpen(false)}
        title="افزودن دستگاه به قرارداد"
        footer={
          <>
            <Button variant="secondary" onClick={() => setEditDevicePickerModalOpen(false)}>
              انصراف
            </Button>
            <Button type="button" onClick={() => {
              if (addEditDevice()) setEditDevicePickerModalOpen(false);
            }}>
              افزودن دستگاه‌های انتخاب‌شده به ویرایش
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          {actionError && (
            <div className="bg-danger/10 border border-danger/30 rounded-field p-3">
              <p className="text-xs text-danger whitespace-pre-line">{actionError}</p>
            </div>
          )}
          <div className="flex items-center justify-between gap-3">
            <div className="text-xs text-text-secondary">انتخاب از دستگاه‌های موجود در انبار</div>
            <Button type="button" size="sm" variant="secondary" icon={Plus} onClick={() => setEditAddDeviceModalOpen(true)}>
              افزودن دستگاه جدید
            </Button>
          </div>
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <label className="block text-sm text-text-secondary">دستگاه‌های انبار</label>
              <span className="text-xs text-text-muted">{editNewDevice.device_ids.length.toLocaleString('fa-IR')} انتخاب‌شده</span>
            </div>
            <div className="max-h-56 overflow-y-auto rounded-field border border-border-base divide-y divide-border-base">
              {warehouseOptions
                .filter((option) => !editForm.add_devices.some((item) => Number(item.device_id) === Number(option.value)))
                .map((option) => {
                  const selected = editNewDevice.device_ids.includes(String(option.value));
                  return (
                    <label key={option.value} className="flex items-center gap-3 px-3 py-2.5 text-sm cursor-pointer hover:bg-bg-hover">
                      <input type="checkbox" checked={selected}
                        onChange={(event) => setEditNewDevice((prev) => ({
                          ...prev,
                          device_ids: event.target.checked
                            ? [...prev.device_ids, String(option.value)]
                            : prev.device_ids.filter((value) => value !== String(option.value)),
                        }))}
                        className="accent-brand-600"
                      />
                      <span className="font-mono text-xs" data-latin-digits="true">{option.label}</span>
                    </label>
                  );
                })}
            </div>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <JalaliDatePicker label="شروع دستگاه" value={editNewDevice.start_date} minDate={editForm.start_date} maxDate={editForm.end_date || null} onChange={(val) => setEditNewDevice((prev) => ({...prev, start_date: val, end_date: prev.end_date && val && prev.end_date < val ? '' : prev.end_date}))} required />
            <JalaliDatePicker label="پایان دستگاه" value={editNewDevice.end_date} minDate={editNewDevice.start_date || editForm.start_date} maxDate={editForm.end_date || null} onChange={(val) => setEditNewDevice({...editNewDevice,end_date:val})} required />
          </div>
        </div>
      </Modal>

      {/* ═══ افزودن دستگاه جدید از داخل ویرایش قرارداد ═══ */}
      <AddDeviceModal
        open={editAddDeviceModalOpen}
        onClose={() => setEditAddDeviceModalOpen(false)}
        onSuccess={async (newDevice) => {
          await refetchWarehouseDevices();
          setEditNewDevice((prev) => ({
            ...prev,
            device_ids: [...new Set([...prev.device_ids, String(newDevice.id)])],
            start_date: editForm.start_date,
            end_date: editForm.end_date,
          }));
          setActionError('');
        }}
      />

      {/* ═══ مودال افزودن دستگاه ═══ */}
      <Modal
        open={deviceModalOpen}
        onClose={() => setDeviceModalOpen(false)}
        title="افزودن دستگاه به قرارداد"
        footer={
          <>
            <Button variant="secondary" onClick={() => setDeviceModalOpen(false)} disabled={saving}>
              انصراف
            </Button>
            <Button type="submit" form="add-device-form" disabled={saving}>
              {saving ? 'در حال ذخیره...' : 'افزودن'}
            </Button>
          </>
        }
      >
        <Form id="add-device-form" onSubmit={handleAddDevice} className="space-y-4">
          {actionError && (
            <div className="bg-danger/10 border border-danger/30 rounded-field p-3">
              <p className="text-xs text-danger whitespace-pre-line">{actionError}</p>
            </div>
          )}

          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <label className="block text-sm text-text-secondary">دستگاه‌های انبار</label>
              <span className="text-xs text-text-muted">{deviceForm.device_ids.length.toLocaleString('fa-IR')} انتخاب‌شده</span>
            </div>
            <div className="max-h-56 overflow-y-auto rounded-field border border-border-base divide-y divide-border-base">
              {warehouseDevicesLoading ? (
                <p className="p-3 text-xs text-text-muted">در حال بارگذاری دستگاه‌های انبار...</p>
              ) : warehouseDevicesError ? (
                <p className="p-3 text-xs text-danger">بارگذاری دستگاه‌های انبار ناموفق بود. فرم را ببندید و دوباره باز کنید.</p>
              ) : warehouseOptions.map((option) => {
                const selected = deviceForm.device_ids.includes(String(option.value));
                return (
                  <label key={option.value} className="flex items-center gap-3 px-3 py-2.5 text-sm cursor-pointer hover:bg-bg-hover">
                    <input type="checkbox" checked={selected}
                      onChange={(event) => setDeviceForm((prev) => ({
                        ...prev,
                        device_ids: event.target.checked
                          ? [...prev.device_ids, String(option.value)]
                          : prev.device_ids.filter((value) => value !== String(option.value)),
                      }))}
                      className="accent-brand-600"
                    />
                    <span className="font-mono text-xs" data-latin-digits="true">{option.label}</span>
                  </label>
                );
              })}
            </div>
          </div>

          {!warehouseDevicesLoading && !warehouseDevicesError && warehouseDevices?.length === 0 && (
            <div className="bg-warning/10 border border-warning/30 rounded-field p-3">
              <p className="text-xs text-warning">
                هیچ دستگاهی در انبار موجود نیست. ابتدا از بخش «دستگاه‌ها» دستگاه جدید اضافه کنید.
              </p>
            </div>
          )}

          <JalaliDatePicker
            label="تاریخ شروع"
            value={deviceForm.start_date || subscription.start_date}
            minDate={subscription.start_date}
            maxDate={subscription.end_date}
            onChange={(val) => setDeviceForm((prev) => ({ ...prev, start_date: val, end_date: prev.end_date && val && prev.end_date < val ? '' : prev.end_date }))}
            required
          />
          <JalaliDatePicker
            label="تاریخ پایان"
            value={deviceForm.end_date || subscription.end_date}
            minDate={deviceForm.start_date || subscription.start_date}
            maxDate={subscription.end_date}
            onChange={(val) => setDeviceForm({ ...deviceForm, end_date: val })}
            required
          />
        </Form>
      </Modal>

      {/* ═══ مودال افزودن پرداخت ═══ */}
      <Modal
        open={paymentModalOpen}
        onClose={() => setPaymentModalOpen(false)}
        title="افزودن پرداخت"
        footer={
          <>
            <Button variant="secondary" onClick={() => setPaymentModalOpen(false)} disabled={saving}>
              انصراف
            </Button>
            <Button type="submit" form="add-payment-form" disabled={saving}>
              {saving ? 'در حال ذخیره...' : 'افزودن'}
            </Button>
          </>
        }
      >
        <Form id="add-payment-form" onSubmit={handleAddPayment} className="space-y-4">
          {actionError && (
            <div className="bg-danger/10 border border-danger/30 rounded-field p-3">
              <p className="text-xs text-danger whitespace-pre-line">{actionError}</p>
            </div>
          )}

          <Input
            type="number"
            label="مبلغ (ریال)"
            value={paymentForm.amount}
            onChange={(e) => setPaymentForm({ ...paymentForm, amount: e.target.value })}
            placeholder="مثلاً 50000000"
            required
          />
          <JalaliDatePicker
            label="تاریخ واقعی دریافت وجه"
            value={paymentForm.payment_date}
          maxDate={todayGregorian()}
            onChange={(val) => setPaymentForm({ ...paymentForm, payment_date: val })}
            required
          />
          <Select
            label="روش تخصیص دریافتی"
            value={paymentForm.allocation_mode}
            onChange={(e) => setPaymentForm({ ...paymentForm, allocation_mode: e.target.value, allocations: {} })}
            options={[
              { value: 'automatic', label: 'خودکار؛ از قدیمی‌ترین قسط سررسیدشده' },
              { value: 'manual', label: 'انتخاب دستی اقساط' },
              { value: 'contract_advance', label: 'پیش‌پرداخت قرارداد؛ بدون اتصال به قسط' },
              { value: 'credit', label: 'ثبت به‌عنوان اعتبار مشتری؛ بدون تخصیص' },
            ]}
          />
          {paymentForm.allocation_mode === 'manual' && (
            <div className="space-y-2 rounded-field border border-border-base p-3">
              <div className="text-xs font-medium text-text-secondary">مبلغی که به هر قسط تخصیص می‌دهید</div>
              {(subscription.installment_plan?.installments || []).filter((item) => item.status === 'active' && Number(item.remaining_amount) > 0).map((item) => (
                <div key={item.id} className="grid grid-cols-[1fr_150px] items-center gap-3">
                  <div className="text-xs text-text-secondary">
                    قسط {item.number} · سررسید {toPersianDigits(toJalali(item.due_date))} · مانده {Number(item.remaining_amount).toLocaleString('fa-IR')} ریال
                  </div>
                  <Input
                    type="number"
                    value={paymentForm.allocations?.[item.id] || ''}
                    onChange={(e) => setPaymentForm((prev) => ({
                      ...prev,
                      allocations: { ...prev.allocations, [item.id]: e.target.value },
                    }))}
                    placeholder="مبلغ تخصیص"
                  />
                </div>
              ))}
            </div>
          )}
          <Input
            label="توضیحات"
            value={paymentForm.description}
            onChange={(e) => setPaymentForm({ ...paymentForm, description: e.target.value })}
            placeholder="مثلاً پرداخت برای ۲ دستگاه"
          />
        </Form>
      </Modal>

      <Modal
        open={reversalModalOpen}
        onClose={() => setReversalModalOpen(false)}
        title="برگشت یا اصلاح پرداخت"
        footer={
          <>
            <Button variant="secondary" onClick={() => setReversalModalOpen(false)} disabled={saving}>انصراف</Button>
            <Button type="submit" form="reverse-payment-form" variant="danger" disabled={saving}>
              {saving ? 'در حال ثبت...' : 'ثبت برگشت'}
            </Button>
          </>
        }
      >
        <Form id="reverse-payment-form" onSubmit={handleReversePayment} className="space-y-4">
          {actionError && <div role="alert" className="bg-danger/10 border border-danger/30 rounded-field p-3"><p className="text-xs text-danger whitespace-pre-line">{actionError}</p></div>}
          <p className="text-xs text-text-secondary leading-6">
            پرداخت اصلی حذف یا بازنویسی نمی‌شود. مبلغ برگشت به‌صورت سابقه مستقل ثبت می‌شود و در صورت نیاز، مبلغ اصلاح‌شده را می‌توان با یک پرداخت جدید ثبت کرد.
          </p>
          <Input
            type="number"
            label="مبلغ برگشت (ریال)"
            value={reversalForm.amount}
            onChange={(e) => setReversalForm({ ...reversalForm, amount: e.target.value })}
            placeholder="خالی بماند = برگشت کامل مانده پرداخت"
          />
          <Input
            label="دلیل برگشت یا اصلاح"
            value={reversalForm.reason}
            onChange={(e) => setReversalForm({ ...reversalForm, reason: e.target.value })}
            required
          />
        </Form>
      </Modal>

      <Modal
        open={planRevisionModalOpen}
        onClose={() => setPlanRevisionModalOpen(false)}
        title={subscription.installment_plan ? 'بازتنظیم برنامه اقساط' : 'ایجاد برنامه اقساط'}
        footer={
          <>
            <Button variant="secondary" onClick={() => setPlanRevisionModalOpen(false)} disabled={saving}>انصراف</Button>
            <Button type="submit" form="revise-installment-plan-form" disabled={saving}>{saving ? 'در حال ذخیره...' : 'ثبت برنامه جدید'}</Button>
          </>
        }
      >
        <Form id="revise-installment-plan-form" onSubmit={handleReviseInstallmentPlan} className="space-y-4">
          {actionError && <div className="bg-danger/10 border border-danger/30 rounded-field p-3"><p className="text-xs text-danger whitespace-pre-line">{actionError}</p></div>}
          <Input
            label="مبلغ جدید قرارداد (ریال؛ اختیاری)"
            value={planRevisionForm.contract_price}
            onChange={(e) => setPlanRevisionForm({ ...planRevisionForm, contract_price: e.target.value })}
            placeholder={Number(subscription.price || 0).toLocaleString('en-US')}
          />
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <Input type="number" label="تعداد اقساط جدید" value={planRevisionForm.installment_count} onChange={(e) => setPlanRevisionForm({ ...planRevisionForm, installment_count: e.target.value })} />
            <Input type="number" label="فاصله اقساط (ماه)" value={planRevisionForm.interval_months} onChange={(e) => setPlanRevisionForm({ ...planRevisionForm, interval_months: e.target.value })} />
            <Select label="روش محاسبه" value={planRevisionForm.calculation_mode} onChange={(e) => setPlanRevisionForm({ ...planRevisionForm, calculation_mode: e.target.value })} options={[
              { value: 'equal', label: 'اقساط مساوی' },
              { value: 'custom', label: 'مبالغ دلخواه' },
            ]} />
            <Select label="نحوه مدیریت مازاد دریافتی" value={planRevisionForm.surplus_policy} onChange={(e) => setPlanRevisionForm({ ...planRevisionForm, surplus_policy: e.target.value })} options={[
              { value: 'credit', label: 'نگهداری به‌عنوان اعتبار مشتری' },
              { value: 'future', label: 'تخصیص به اقساط آینده' },
            ]} />
          </div>
          <JalaliDatePicker
            label="سررسید اولین قسط برنامه جدید"
            value={planRevisionForm.first_due_date}
            onChange={(value) => setPlanRevisionForm({ ...planRevisionForm, first_due_date: value })}
          />
          {planRevisionForm.calculation_mode === 'custom' && (
            <Input
              label="مبالغ اقساط به ترتیب (با نقطه‌ویرگول جدا کنید)"
              value={planRevisionForm.custom_amounts_text}
              onChange={(e) => setPlanRevisionForm({ ...planRevisionForm, custom_amounts_text: e.target.value })}
              placeholder="مثلاً 20,000,000؛ 30,000,000"
            />
          )}
          <p className="text-[11px] text-text-muted leading-5">
            اگر مبلغ جدید وارد شود، مبلغ قرارداد تغییر می‌کند و برنامه بر اساس مبلغ‌های قبلاً تخصیص‌یافته دوباره محاسبه می‌شود؛ در غیر این صورت فقط مانده برنامه فعلی بازتنظیم خواهد شد. مبالغ اقساط تسویه‌شده، بخش پرداخت‌شده اقساط نیمه‌تسویه و تخصیص‌های قبلی تغییر نمی‌کنند و نسخه قبلی برای تاریخچه باقی می‌ماند.
          </p>
        </Form>
      </Modal>

      <Modal
        open={allocationModalOpen}
        onClose={() => setAllocationModalOpen(false)}
        title="تخصیص اعتبار به اقساط"
        footer={
          <>
            <Button variant="secondary" onClick={() => setAllocationModalOpen(false)} disabled={saving}>انصراف</Button>
            <Button type="submit" form="allocate-credit-form" disabled={saving}>{saving ? 'در حال ذخیره...' : 'ثبت تخصیص'}</Button>
          </>
        }
      >
        <Form id="allocate-credit-form" onSubmit={handleAllocateExistingReceipt} className="space-y-4">
          {actionError && <div className="bg-danger/10 border border-danger/30 rounded-field p-3"><p className="text-xs text-danger whitespace-pre-line">{actionError}</p></div>}
          <Select
            label="روش تخصیص"
            value={allocationForm.allocation_mode}
            onChange={(e) => setAllocationForm({ allocation_mode: e.target.value, allocations: {} })}
            options={[
              { value: 'manual', label: 'انتخاب دستی اقساط' },
              { value: 'automatic', label: 'خودکار؛ از قدیمی‌ترین قسط سررسیدشده' },
            ]}
          />
          {allocationForm.allocation_mode === 'manual' && (
            <div className="space-y-2">
              {(subscription.installment_plan?.installments || []).filter((item) => item.status === 'active' && Number(item.remaining_amount) > 0).map((item) => (
                <div key={item.id} className="grid grid-cols-[1fr_140px] items-center gap-3">
                  <div className="text-xs text-text-secondary">قسط {item.number} · {toPersianDigits(toJalali(item.due_date))} · مانده {Number(item.remaining_amount).toLocaleString('fa-IR')} ریال</div>
                  <Input
                    type="number"
                    value={allocationForm.allocations?.[item.id] || ''}
                    onChange={(e) => setAllocationForm((prev) => ({ ...prev, allocations: { ...prev.allocations, [item.id]: e.target.value } }))}
                    placeholder="مبلغ"
                  />
                </div>
              ))}
            </div>
          )}
        </Form>
      </Modal>

      {/* ═══ مودال لغو قرارداد ═══ */}
      <Modal
        open={cancelModalOpen}
        onClose={() => setCancelModalOpen(false)}
        title="لغو قرارداد"
        footer={
          <>
            <Button variant="secondary" onClick={() => setCancelModalOpen(false)} disabled={saving}>
              انصراف
            </Button>
            <Button
              variant="danger"
              onClick={handleCancel}
              disabled={saving}
              icon={XCircle}
            >
              {saving ? 'در حال لغو...' : 'لغو قرارداد'}
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="bg-warning/10 border border-warning/30 rounded-field p-4 flex items-start gap-3">
            <AlertTriangle size={20} className="text-warning flex-shrink-0 mt-0.5" />
            <div>
              <h4 className="text-sm font-semibold text-warning mb-1">
                هشدار
              </h4>
              <p className="text-xs text-text-secondary leading-relaxed">
                با لغو قرارداد:
              </p>
              <ul className="text-xs text-text-secondary leading-relaxed mt-2 space-y-1 list-disc list-inside">
                <li>دسترسی دستگاه‌های متصل به این قرارداد پایان می‌یابد</li>
                <li>وضعیت قرارداد به «لغو‌شده» تغییر می‌کند</li>
                <li>سوابق قرارداد و عملیات مالی برای تاریخچه حفظ می‌شود</li>
                <li>لغو نهایی است و امکان فعال‌سازی مجدد وجود ندارد؛ در صورت نیاز باید قرارداد جدید ثبت شود</li>
              </ul>
            </div>
          </div>

          <p className="text-sm text-text-secondary">
            آیا از لغو نهایی قرارداد
            <span className="font-mono font-bold text-text-primary mx-1">
              {toPersianDigits(subscription.contract_number)}
            </span>
            اطمینان دارید؟
          </p>
        </div>
      </Modal>

    </div>
  );
}


function DeviceHistoryModalHost({ deviceHistoryId, onClose, onOperationSaved }) {
  return (
    <DeviceHistoryModal
      open={Boolean(deviceHistoryId)}
      deviceId={deviceHistoryId}
      onClose={onClose}
      onOperationSaved={onOperationSaved}
    />
  );
}


const changeFieldLabels = {
  ...paymentChangeFieldLabels,
  name: 'نام سازمان',
  code: 'کد سازمان',
  registration_number: 'شماره ثبت',
  economy_code: 'کد اقتصادی',
  phone: 'تلفن',
  email: 'ایمیل',
  address: 'آدرس',
  website: 'وب‌سایت',
  first_name: 'نام',
  last_name: 'نام خانوادگی',
  mobile: 'موبایل',
  national_id: 'کد ملی',
  start_date: 'تاریخ شروع قرارداد',
  end_date: 'تاریخ پایان قرارداد',
  payment_date: 'تاریخ پرداخت',
  notes: 'یادداشت قرارداد',
  status: 'وضعیت قرارداد',
  schedule: 'نسخه برنامه اقساط',
};

const entityLabels = {
  Organization: 'اطلاعات سازمان',
  User: 'اطلاعات مشتری',
  Subscription: 'اطلاعات قرارداد',
  SubscriptionPayment: 'اطلاعات پرداخت',
  SubscriptionPaymentAllocation: 'تخصیص دریافتی',
  SubscriptionInstallmentPlan: 'برنامه اقساط',
  SubscriptionDevice: 'دستگاه قرارداد',
};

const dateChangeFields = new Set([
  ...paymentChangeDateFields,
  'start_date',
  'end_date',
  'payment_date',
  'created_at',
  'updated_at',
]);

function formatChangeValue(value, fieldName = '') {
  if (value === null || value === undefined || value === '') return '—';
  if (paymentChangeDateFields.has(fieldName)) {
    return formatPaymentChangeFieldValue(value, fieldName, toJalali);
  }
  if (dateChangeFields.has(fieldName)) {
    return toJalali(value) || String(value);
  }
  return String(value);
}

function formatOperationDateTime(value) {
  return formatJalaliDateTime(value) || String(value);
}

function getChangeDisplay(change) {
  const entityLabel = entityLabels[change.entity_type] || change.entity_type || 'اطلاعات';
  const fieldLabel = changeFieldLabels[change.field_name] || change.field_name || 'تغییر';

  if (change.entity_type === 'SubscriptionPaymentAllocation') {
    const allocation = (() => {
      try {
        return JSON.parse(change.new_value || '');
      } catch {
        return null;
      }
    })();
    if (allocation) {
      const isCreditOnly = allocation.allocation_type === 'credit';
      const target = isCreditOnly
        ? 'اعتبار مشتری (بدون تخصیص)'
        : allocation.allocation_type === 'contract_advance'
          ? 'پیش‌پرداخت قرارداد'
          : `قسط ${allocation.installment_number ?? '—'}`;
      const amount = Number(allocation.amount || 0).toLocaleString('fa-IR');
      const remaining = Number(allocation.unallocated_after || 0).toLocaleString('fa-IR');
      return {
        label: `دریافتی #${allocation.payment_id}`,
        oldValue: 'بدون تخصیص جدید',
        newValue: isCreditOnly
          ? `اعتبار آزاد ثبت‌شده ${remaining} ریال`
          : `${target} · ${amount} ریال · اعتبار باقی‌مانده ${remaining} ریال`,
        entityLabel,
      };
    }
  }

  if (change.entity_type === 'SubscriptionInstallmentPlan' && change.field_name === 'schedule') {
    const formatPlan = (raw) => {
      if (!raw) return 'بدون برنامه فعال یا بدون مانده قابل تقسیط';
      const parsedPlan = (() => {
        try {
          return { ok: true, value: JSON.parse(raw) };
        } catch {
          return { ok: false, value: null };
        }
      })();
      if (!parsedPlan.ok) return String(raw);
      const plan = parsedPlan.value;
      if (!plan) return 'بدون برنامه فعال یا بدون مانده قابل تقسیط';
      const amount = Number(plan.scheduled_amount || 0).toLocaleString('fa-IR');
      const installments = (plan.installments || []).map((item) => {
        const installmentAmount = Number(item.amount || 0).toLocaleString('fa-IR');
        const paidAmount = Number(item.allocated_amount || 0).toLocaleString('fa-IR');
        const dueDate = toJalali(item.due_date) || item.due_date;
        return `قسط ${item.number}: ${installmentAmount} ریال، پرداخت‌شده ${paidAmount} ریال، سررسید ${dueDate}`;
      }).join('؛ ');
      return [
        `نسخه ${plan.version}`,
        `مبلغ قابل تقسیط ${amount} ریال`,
        `${plan.installment_count} قسط`,
        `فاصله ${plan.interval_months} ماه`,
        installments,
      ].filter(Boolean).join(' · ');
    };
    return {
      label: fieldLabel,
      oldValue: formatPlan(change.old_value),
      newValue: formatPlan(change.new_value),
      entityLabel,
    };
  }

  return {
    label: fieldLabel,
    oldValue: formatChangeValue(change.old_value, change.field_name),
    newValue: formatChangeValue(change.new_value, change.field_name),
    entityLabel,
  };
}

function DetailItem({ icon: Icon, label, value, color, mono }) {
  return (
    <div className="flex items-start gap-3">
      <div className="w-10 h-10 rounded-field bg-bg-base flex items-center justify-center flex-shrink-0">
        <Icon size={16} className="text-text-muted" />
      </div>
      <div className="min-w-0">
        <div className="text-[10px] text-text-muted mb-0.5">{label}</div>
        <div className={`text-sm ${color || 'text-text-primary'} ${mono ? 'font-mono' : ''} truncate`}>
          {value || '—'}
        </div>
      </div>
    </div>
  );
}
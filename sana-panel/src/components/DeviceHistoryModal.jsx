import Form from './Form.jsx';
import { useEffect, useRef, useState } from 'react';
import { Plus, RotateCcw } from 'lucide-react';
import Badge from './Badge';
import Button from './Button';
import Input from './Input';
import Select from './Select';
import LoadingSpinner from './LoadingSpinner';
import ErrorState from './ErrorState';
import { getApiErrorMessage } from '../utils/apiErrorMessage.js';
import AddDeviceModal from './AddDeviceModal';
import Modal from './Modal';
import {
  devicesAPI,
  deviceLifecycleAPI,
  deviceReplacementAPI,
  deviceOperationsAPI,
  deviceOwnershipHistoryAPI,
  deviceCustomerAccessHistoryAPI,
  vehiclesAPI,
  usersAPI,
} from '../api/services/fleet';
import { toJalali } from '../utils/dateUtils';
import { useAuth } from '../context/AuthContext';
import { organizationsAPI, branchesAPI } from '../api/services/organizations';
import { subscriptionsAPI } from '../api/services/subscriptions';
import { getManagementStatus } from '../utils/deviceStatus';
import { fetchAllPages } from '../utils/fetchAllPages';

const getVehiclesWithoutBranch = (vehicles) => vehicles.filter((vehicle) => !vehicle.branch_name);

const deviceOperationTypeMap = {
  return_for_repair: 'بازگشت برای تعمیر',
  return_to_warehouse: 'بازگشت به انبار سانا',
  return_replacement: 'بازگشت دستگاه جایگزین پس از تعمیر',
  repaired: 'اتمام تعمیر',
  temporary_replacement: 'جایگزینی موقت',
  permanent_replacement: 'تعویض دائمی',
  lost: 'گم‌شدن',
  stolen: 'سرقت',
  found: 'پیدا شدن دستگاه',
  disposition: 'تعیین تکلیف دستگاه',
  transfer_customer: 'انتقال به مشتری دیگر',
  assign_branch: 'تخصیص به شعبه',
  assigned_to_branch: 'تخصیص به شعبه',
  transfer_branch: 'انتقال بین شعب',
  release_branch: 'خروج از شعبه',
  released_from_branch: 'خروج از شعبه',
  transfer_vehicle: 'انتقال بین خودروها',
  retire: 'خارج کردن از چرخه استفاده',
  dispose: 'امحاء',
};

const deviceOperationReasonMap = {
  repair: 'تعمیر',
  replacement: 'تعویض',
  defective: 'خرابی',
  other: 'سایر',
};

const deviceReplacementTypeMap = {
  temporary_repair: 'جایگزینی موقت برای تعمیر',
  permanent_replacement: 'تعویض دائمی',
};

export default function DeviceHistoryModal({ open, deviceId, onClose, onOperationSaved }) {
  const [historyDevice, setHistoryDevice] = useState(null);
  const [historyEvents, setHistoryEvents] = useState([]);
  const [replacementRelations, setReplacementRelations] = useState([]);
  const [operationHistory, setOperationHistory] = useState([]);
  const [ownershipHistory, setOwnershipHistory] = useState([]);
  const [customerAccessHistory, setCustomerAccessHistory] = useState([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState('');
  const { isSiteAdmin } = useAuth();
  const [replacementCandidates, setReplacementCandidates] = useState([]);
  const [replacementCandidatesError, setReplacementCandidatesError] = useState(null);
  const [operationTargetsError, setOperationTargetsError] = useState(null);
  const [operationTargets, setOperationTargets] = useState({ organizations: [], users: [], branches: [], vehicles: [], subscriptions: [] });
  const [replacementModalOpen, setReplacementModalOpen] = useState(false);
  const [operationSaving, setOperationSaving] = useState(false);
  const transferTargetsRequestRef = useRef(0);
  const [operationForm, setOperationForm] = useState({
    operation_type: 'return_for_repair',
    replacement_type: 'temporary_repair',
    replacement_device: '',
    reason: 'repair',
    description: '',
    target_organization: '',
    target_user: '',
    target_branch: '',
    target_vehicle: '',
    target_subscription: '',
  });

  useEffect(() => {
    let cancelled = false;

    if (!open || !deviceId) {
      transferTargetsRequestRef.current += 1;
      // This effect intentionally resets modal-local state when the modal closes.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setOperationTargets({ organizations: [], users: [], branches: [], vehicles: [], subscriptions: [] });
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setHistoryDevice(null);
      setHistoryEvents([]);
      setReplacementRelations([]);
      setOperationHistory([]);
      setOwnershipHistory([]);
      setCustomerAccessHistory([]);
      setHistoryError('');
      setReplacementCandidatesError(null);
      setOperationTargetsError(null);
      return undefined;
    }

    transferTargetsRequestRef.current += 1;
    // Do not carry target choices from a previously selected device.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setOperationTargets({ organizations: [], users: [], branches: [], vehicles: [], subscriptions: [] });

    const loadHistory = async () => {
      setHistoryLoading(true);
      setHistoryError('');

      try {
        const [device, historyResult, replacementResult, operationResult, ownershipResult, accessResult] = await Promise.all([
          devicesAPI.get(deviceId),
          fetchAllPages(deviceLifecycleAPI.list, { device: deviceId }),
          fetchAllPages(deviceReplacementAPI.list, { device: deviceId }),
          fetchAllPages(deviceOperationsAPI.list, { device: deviceId }),
          ...(isSiteAdmin ? [
            fetchAllPages(deviceOwnershipHistoryAPI.list, { device: deviceId }),
            fetchAllPages(deviceCustomerAccessHistoryAPI.list, { device: deviceId }),
          ] : [Promise.resolve([]), Promise.resolve([])]),
        ]);

        if (cancelled) return;

        setHistoryDevice(device);
        setHistoryEvents(historyResult);
        setReplacementRelations(replacementResult);
        if (isSiteAdmin) {
          setOperationForm({
            operation_type: 'return_for_repair',
            replacement_type: 'temporary_repair',
            replacement_device: '',
            reason: 'repair',
            description: '',
            target_organization: '',
            target_user: '',
            target_branch: '',
            target_vehicle: '',
            target_subscription: '',
          });
          const pendingForSource = replacementResult.filter((relation) => (
            relation.source_device === device.id
            && relation.replacement_type === 'temporary_repair'
            && !relation.returned_at
          ));
          const isPendingReplacementUnit = replacementResult.some((relation) => (
            relation.replacement_device === device.id
            && relation.replacement_type === 'temporary_repair'
            && !relation.returned_at
          ));
          if (device.management_status === 'in_repair' && pendingForSource.length === 1) {
            setOperationForm((current) => ({
              ...current,
              operation_type: 'return_replacement',
              replacement_type: 'temporary_repair',
              replacement_device: pendingForSource[0].replacement_device,
              reason: 'repair',
            }));
          } else if (pendingForSource.length > 0 || isPendingReplacementUnit) {
            setOperationForm((current) => ({
              ...current,
              operation_type: '',
              replacement_device: '',
              replacement_type: '',
            }));
          }
        }
        setOperationHistory(operationResult);
        setOwnershipHistory(ownershipResult);
        setCustomerAccessHistory(accessResult);
        try {
          const warehouseList = await fetchAllPages(
            devicesAPI.list,
            { in_warehouse: 'true', page_size: 200 },
          );
          setReplacementCandidates(warehouseList.filter((item) => item.id !== device.id));
          setReplacementCandidatesError(null);
        } catch (warehouseErr) {
          console.error('Error loading replacement candidates:', warehouseErr);
          setReplacementCandidates([]);
          setReplacementCandidatesError(warehouseErr);
        }
      } catch (err) {
        if (cancelled) return;
        console.error('Error loading device history:', err);
        setHistoryDevice(null);
        setHistoryEvents([]);
        setReplacementRelations([]);
        setOperationHistory([]);
        setOwnershipHistory([]);
        setCustomerAccessHistory([]);
        setHistoryError('خطا در دریافت تاریخچه دستگاه');
      } finally {
        if (!cancelled) setHistoryLoading(false);
      }
    };

    loadHistory();

    return () => {
      cancelled = true;
      transferTargetsRequestRef.current += 1;
    };
  }, [open, deviceId, isSiteAdmin]);

  const loadReplacementCandidates = async () => {
    if (!historyDevice) return;
    setReplacementCandidatesError(null);
    try {
      const list = await fetchAllPages(
        devicesAPI.list,
        { in_warehouse: 'true', page_size: 200 },
      );
      setReplacementCandidates(list.filter((item) => item.id !== historyDevice.id));
    } catch (err) {
      console.error('Error loading replacement candidates:', err);
      setReplacementCandidates([]);
      setReplacementCandidatesError(err);
    }
  };

  const loadOrganizationTransferTargets = async (organizationId) => {
    const requestId = ++transferTargetsRequestRef.current;
    setOperationTargetsError(null);
    setOperationTargets((current) => ({
      ...current,
      vehicles: [],
      subscriptions: [],
    }));
    if (!organizationId) {
      setOperationTargets((current) => ({ ...current, branches: [], vehicles: [], subscriptions: [] }));
      return;
    }
    try {
      const [vehicles, subscriptions] = await Promise.all([
        fetchAllPages((params) => vehiclesAPI.list({ ...params, organization: organizationId })).then(getVehiclesWithoutBranch),
        fetchAllPages((params) => subscriptionsAPI.list({ ...params, status: 'active', customer_type: 'organization', organization: organizationId })),
      ]);
      if (requestId !== transferTargetsRequestRef.current) return;
      setOperationTargets((current) => ({ ...current, vehicles, subscriptions }));
    } catch (err) {
      console.error('Error loading target organization branches and vehicles:', err);
      if (requestId === transferTargetsRequestRef.current) {
        setOperationTargets((current) => ({ ...current, branches: [], vehicles: [], subscriptions: [] }));
        setOperationTargetsError(err);
      }
    }
  };

  const loadPersonalTransferSubscriptions = async (userId) => {
    const requestId = ++transferTargetsRequestRef.current;
    setOperationTargetsError(null);
    setOperationTargets((current) => ({
      ...current,
      branches: [],
      vehicles: [],
      subscriptions: [],
    }));
    if (!userId) {
      setOperationTargets((current) => ({ ...current, subscriptions: [] }));
      return;
    }
    try {
      const subscriptions = await fetchAllPages((params) => subscriptionsAPI.list({
        ...params,
        status: 'active',
        customer_type: 'personal',
        user: userId,
      }));
      if (requestId !== transferTargetsRequestRef.current) return;
      setOperationTargets((current) => ({ ...current, subscriptions }));
    } catch (err) {
      console.error('Error loading target personal subscriptions:', err);
      if (requestId === transferTargetsRequestRef.current) {
        setOperationTargets((current) => ({ ...current, subscriptions: [] }));
        setOperationTargetsError(err);
      }
    }
  };

  const loadOperationTargets = async (operationType) => {
    if (!historyDevice) return;
    const requestId = ++transferTargetsRequestRef.current;
    setOperationTargetsError(null);
    const deviceIdForRequest = historyDevice.id;
    if (operationType === 'transfer_customer') {
      setOperationTargets((current) => ({
        ...current,
        organizations: [],
        users: [],
        branches: [],
        vehicles: [],
        subscriptions: [],
      }));
    }
    try {
      const normalize = (result) => Array.isArray(result) ? result : result.results || [];
      if (operationType === 'transfer_branch') {
        const organizationId = historyDevice.current_holder_organization || historyDevice.organization;
        setOperationTargets((current) => ({ ...current, branches: [] }));
        if (!organizationId) return;
      }
      if (operationType === 'transfer_vehicle') {
        const organizationId = historyDevice.current_holder_organization || historyDevice.organization;
        const userId = historyDevice.current_holder_user || historyDevice.owner_user;
        setOperationTargets((current) => ({ ...current, vehicles: [] }));
        if (!organizationId && !userId) return;
      }
      if (operationType === 'disposition') {
        const [orgs, users, subs, vehicles] = await Promise.all([
          fetchAllPages(organizationsAPI.list),
          fetchAllPages(usersAPI.list),
          fetchAllPages((params) => subscriptionsAPI.list({ ...params, status: 'active' })),
          fetchAllPages((params) => vehiclesAPI.list({
            ...params,
            ...(historyDevice.organization ? { organization: historyDevice.organization } : {}),
          })),
        ]);
        if (requestId !== transferTargetsRequestRef.current || deviceIdForRequest !== historyDevice.id) return;
        setOperationTargets((current) => ({
          ...current,
          organizations: orgs,
          users,
          subscriptions: normalize(subs),
          vehicles: getVehiclesWithoutBranch(normalize(vehicles)),
        }));
      } else if (operationType === 'transfer_customer') {
        const [orgs, users] = await Promise.all([
          fetchAllPages(organizationsAPI.list),
          fetchAllPages(usersAPI.list),
        ]);
        if (requestId !== transferTargetsRequestRef.current || deviceIdForRequest !== historyDevice.id) return;
        setOperationTargets((current) => ({
          ...current,
          organizations: orgs,
          users,
          branches: [],
          vehicles: [],
          subscriptions: [],
        }));
      } else if (operationType === 'transfer_branch') {
        const organizationId = historyDevice.current_holder_organization || historyDevice.organization;
        const branches = await fetchAllPages((params) => branchesAPI.list({ ...params, ...(organizationId ? { organization: organizationId } : {}) }));
        if (requestId !== transferTargetsRequestRef.current || deviceIdForRequest !== historyDevice.id) return;
        setOperationTargets((current) => ({ ...current, branches: normalize(branches).filter((item) => item.status === 'active') }));
      } else if (operationType === 'transfer_vehicle') {
        const organizationId = historyDevice.current_holder_organization || historyDevice.organization;
        const userId = historyDevice.current_holder_user || historyDevice.owner_user;
        const targetFilter = organizationId ? { organization: organizationId } : userId ? { owner_user: userId } : {};
        const vehicles = await fetchAllPages((params) => vehiclesAPI.list({ ...params, ...targetFilter }));
        if (requestId !== transferTargetsRequestRef.current || deviceIdForRequest !== historyDevice.id) return;
        setOperationTargets((current) => ({
          ...current,
          vehicles: normalize(vehicles).filter((item) => (
            item.id !== historyDevice.vehicle && !item.has_device_reserving_vehicle
          )),
        }));
      }
    } catch (err) {
      if (requestId === transferTargetsRequestRef.current) {
        console.error('Error loading operation targets:', err);
        setOperationTargetsError(err);
      }
    }
  };

  const handleDeviceOperation = async (e) => {
    e.preventDefault();
    if (!historyDevice) return;
    if (operationForm.operation_type === 'transfer_customer') {
      const hasExactlyOneTargetCustomer = Boolean(operationForm.target_organization) !== Boolean(operationForm.target_user);
      if (!hasExactlyOneTargetCustomer || !operationForm.target_subscription) {
        alert('برای انتقال دستگاه، انتخاب دقیقاً یک مشتری مقصد و یک قرارداد فعال متعلق به همان مشتری الزامی است.');
        return;
      }
    }
    setOperationSaving(true);
    try {
      const payload = {
        device: historyDevice.id,
        operation_type: operationForm.operation_type,
        reason: operationForm.reason || '',
        description: operationForm.description || '',
      };

      ['target_organization', 'target_user', 'target_branch', 'target_vehicle', 'target_subscription'].forEach((key) => {
        if (operationForm[key]) payload[key] = Number(operationForm[key]);
      });

      if (operationForm.replacement_device) {
        payload.replacement_device = Number(operationForm.replacement_device);
        payload.replacement_type = operationForm.replacement_type;
      }

      await deviceOperationsAPI.create(payload);

      setOperationForm({
        operation_type: 'return_for_repair',
        replacement_type: 'temporary_repair',
        replacement_device: '',
        reason: 'repair',
        description: '',
        target_organization: '',
        target_user: '',
        target_branch: '',
        target_vehicle: '',
        target_subscription: '',
      });

      const updatedDevice = await devicesAPI.get(historyDevice.id);
      const [historyResult, replacementResult, operationResult] = await Promise.all([
        fetchAllPages(deviceLifecycleAPI.list, { device: historyDevice.id }),
        fetchAllPages(deviceReplacementAPI.list, { device: historyDevice.id }),
        fetchAllPages(deviceOperationsAPI.list, { device: historyDevice.id }),
      ]);
      setHistoryDevice(updatedDevice);
      setHistoryEvents(historyResult);
      setReplacementRelations(replacementResult);
      setOperationHistory(operationResult);
      if (onOperationSaved) await onOperationSaved();
      onClose();
    } catch (err) {
      console.error('Error saving device operation:', err);
      const data = err.response?.data;
      const message = typeof data === 'string'
        ? data
        : data?.detail
          ? data.detail
          : data
            ? Object.entries(data).map(([key, value]) => `${key}: ${Array.isArray(value) ? value[0] : value}`).join('\n')
            : 'ثبت عملیات ناموفق بود';
      alert(message);
    } finally {
      setOperationSaving(false);
    }
  };

  const handleReplacementCreated = async (createdDevice) => {
    setReplacementModalOpen(false);
    await loadReplacementCandidates();
    setOperationForm((current) => ({
      ...current,
      replacement_device: createdDevice.id,
    }));
  };

  const pendingTemporaryReplacements = replacementRelations.filter((relation) => (
    relation.source_device === historyDevice?.id
    && relation.replacement_type === 'temporary_repair'
    && !relation.returned_at
  ));
  const isPendingTemporaryReplacementUnit = replacementRelations.some((relation) => (
    relation.replacement_device === historyDevice?.id
    && relation.replacement_type === 'temporary_repair'
    && !relation.returned_at
  ));
  const hasPendingTemporaryReplacement = pendingTemporaryReplacements.length > 0
    || isPendingTemporaryReplacementUnit;
  const canReturnTemporaryReplacement = historyDevice?.management_status === 'in_repair'
    && pendingTemporaryReplacements.length === 1;
  const canAddFollowUpReplacement = ['faulty', 'in_repair', 'lost', 'stolen'].includes(historyDevice?.management_status)
    && pendingTemporaryReplacements.length === 0;
  const canReturnToWarehouse = ['installed', 'active', 'ready', 'disconnected'].includes(historyDevice?.management_status)
    && !isPendingTemporaryReplacementUnit;
  const operationNeedsReplacement = ['return_for_repair', 'lost', 'temporary_replacement', 'permanent_replacement'].includes(operationForm.operation_type);
  const operationNeedsReplacementType = operationNeedsReplacement && Boolean(operationForm.replacement_device);

  const handleClose = () => {
    transferTargetsRequestRef.current += 1;
    setOperationTargets({ organizations: [], users: [], branches: [], vehicles: [], subscriptions: [] });
    onClose();
  };

  const closeModal = () => {
    if (!historyLoading) handleClose();
  };

  return (
    <Modal
      open={open}
      onClose={closeModal}
      title={historyDevice ? <span data-latin-digits="true">تاریخچه دستگاه {historyDevice.imei}</span> : 'تاریخچه دستگاه'}
      footer={<Button variant="secondary" onClick={handleClose}>بستن</Button>}
    >
      <div className="space-y-5">
        {historyLoading && <LoadingSpinner />}

        {historyError && !historyLoading && (
          <div className="rounded-card border border-danger/20 bg-danger/5 p-4 text-sm text-danger">
            {historyError}
          </div>
        )}

        {!historyLoading && historyDevice && (
          <>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 rounded-card border border-border-base bg-bg-base p-4">
              <div>
                <div className="text-[11px] text-text-muted">مدل دستگاه</div>
                <div className="text-sm text-text-primary mt-1">
                  {historyDevice.device_model_manufacturer && historyDevice.device_model_name
                    ? `${historyDevice.device_model_manufacturer} ${historyDevice.device_model_name}`
                    : '—'}
                </div>
              </div>
              <div>
                <div className="text-[11px] text-text-muted">IMEI</div>
                <div data-latin-digits="true" className="text-sm font-mono text-text-primary mt-1">{historyDevice.imei || '—'}</div>
              </div>
              <div>
                <div className="text-[11px] text-text-muted">شماره سیم‌کارت</div>
                <div data-latin-digits="true" dir="ltr" className="text-sm font-mono text-text-primary mt-1 text-right">{historyDevice.sim_number || '—'}</div>
              </div>
              <div>
                <div className="text-[11px] text-text-muted">وضعیت فعلی</div>
                <div className="mt-1">
                  <Badge variant={getManagementStatus(historyDevice.management_status).variant}>
                    {getManagementStatus(historyDevice.management_status).label}
                  </Badge>
                </div>
              </div>
            </div>

            <div className="space-y-3 max-h-[360px] overflow-y-auto pr-1">

              {isSiteAdmin && (
                <>
                  <div className="rounded-card border border-border-base bg-bg-base p-4 space-y-3">
                    <div className="text-sm font-semibold text-text-primary">تاریخچه مالکیت قانونی</div>
                    {ownershipHistory.length === 0 ? (
                      <div className="text-xs text-text-muted text-center py-3">سابقه مالکیتی ثبت نشده است.</div>
                    ) : (
                      <div className="space-y-2">
                        {ownershipHistory.map((period) => (
                          <div key={period.id} className="rounded-card border border-border-base bg-bg-surface p-3">
                            <div className="text-sm font-medium text-text-primary">
                              {period.organization_name || period.owner_name || 'مالک ثبت‌نشده'}
                            </div>
                            <div className="mt-2 text-[11px] text-text-muted">
                              از {period.started_at ? toJalali(period.started_at) : '—'}
                              {' '}تا{' '}
                              {period.ended_at ? toJalali(period.ended_at) : 'اکنون'}
                            </div>
                            {period.reason && <div className="mt-2 text-xs text-text-secondary">دلیل: {period.reason}</div>}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="rounded-card border border-border-base bg-bg-base p-4 space-y-3">
                    <div className="text-sm font-semibold text-text-primary">تاریخچه دسترسی مشتری</div>
                    {customerAccessHistory.length === 0 ? (
                      <div className="text-xs text-text-muted text-center py-3">سابقه دسترسی مشتری ثبت نشده است.</div>
                    ) : (
                      <div className="space-y-2">
                        {customerAccessHistory.map((period) => (
                          <div key={period.id} className="rounded-card border border-border-base bg-bg-surface p-3">
                            <div className="text-sm font-medium text-text-primary">
                              {period.organization_name || period.user_name || 'مشتری ثبت‌نشده'}
                            </div>
                            <div className="mt-2 flex flex-wrap gap-2 text-[11px] text-text-muted">
                              {period.subscription_number && <span>قرارداد: {period.subscription_number}</span>}
                              {period.branch_name && <span>شعبه: {period.branch_name}</span>}
                            </div>
                            <div className="mt-2 text-[11px] text-text-muted">
                              از {period.started_at ? toJalali(period.started_at) : '—'}
                              {' '}تا{' '}
                              {period.ended_at ? toJalali(period.ended_at) : 'اکنون'}
                            </div>
                            {period.reason && <div className="mt-2 text-xs text-text-secondary">دلیل: {period.reason}</div>}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </>
              )}


              {operationHistory.length > 0 && (
                <div className="rounded-card border border-border-base bg-bg-base p-4 space-y-3">
                  <div className="text-sm font-semibold text-text-primary">سوابق عملیات دستگاه</div>
                  <div className="space-y-2">
                    {operationHistory.map((operation) => {
                      const linkedEvent = historyEvents.find((event) => event.device_operation === operation.id)
                        || historyEvents.find((event) =>
                          !event.device_operation
                          && event.description === operation.description
                          && event.subscription === operation.subscription
                          && event.event_date
                          && operation.performed_at
                          && Math.abs(new Date(event.event_date).getTime() - new Date(operation.performed_at).getTime()) <= 5000
                        );

                      return (
                        <div key={operation.id} className="rounded-card border border-border-base bg-bg-surface p-3">
                          <div className="flex items-center justify-between gap-3">
                            <div className="text-sm font-medium text-text-primary">
                              {deviceOperationTypeMap[operation.operation_type] || operation.operation_type_display || 'عملیات دستگاه'}
                            </div>
                            <span className="text-[11px] text-text-muted">
                              {operation.performed_at ? toJalali(operation.performed_at) : '—'}
                            </span>
                          </div>

                          {operation.performed_by_name && (
                            <div className="text-xs text-text-secondary mt-2">
                              انجام‌دهنده: {operation.performed_by_name}
                            </div>
                          )}

                          <div className="flex flex-wrap gap-2 mt-3 text-[11px] text-text-muted">
                            {operation.old_status && (
                              <span>وضعیت قبل: {getManagementStatus(operation.old_status).label}</span>
                            )}
                            {operation.new_status && (
                              <span>وضعیت بعد: {getManagementStatus(operation.new_status).label}</span>
                            )}
                            {operation.subscription_number && <span>قرارداد: {operation.subscription_number}</span>}
                            {linkedEvent?.organization_name && <span>مشتری: {linkedEvent.organization_name}</span>}
                            {linkedEvent?.branch_name && <span>شعبه مقصد: {linkedEvent.branch_name}</span>}
                            {linkedEvent?.vehicle_plate && <span data-latin-digits="true">خودرو: {linkedEvent.vehicle_plate}</span>}
                          </div>

                          {operation.replacement_device_imei && (
                            <div className="text-xs text-text-secondary mt-2">
                              دستگاه جایگزین: <span data-latin-digits="true" className="font-mono">{operation.replacement_device_imei}</span>
                            </div>
                          )}

                          {operation.replacement_type && (
                            <div className="text-xs text-text-secondary mt-2">
                              ماهیت جایگزینی: {deviceReplacementTypeMap[operation.replacement_type] || operation.replacement_type_display || '—'}
                            </div>
                          )}

                          {operation.reason && (
                            <div className="text-xs text-text-secondary mt-2">
                              دلیل: {linkedEvent?.reason_display || deviceOperationReasonMap[operation.reason] || '—'}
                            </div>
                          )}

                          {operation.description && (
                            <div className="text-xs text-text-secondary mt-2 leading-6">{operation.description}</div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {operationHistory.length === 0 && historyEvents.filter((event) => !event.device_operation).length === 0 && (
                <div className="text-sm text-text-muted text-center py-6">هنوز رویدادی ثبت نشده است.</div>
              )}

              {historyEvents.filter((event) => {
                if (event.device_operation) return false;
                return !operationHistory.some((operation) =>
                  event.description === operation.description
                  && event.subscription === operation.subscription
                  && event.event_date
                  && operation.performed_at
                  && Math.abs(new Date(event.event_date).getTime() - new Date(operation.performed_at).getTime()) <= 5000
                );
              }).map((event) => (
                <div key={event.id} className="rounded-card border border-border-base bg-bg-base p-3">
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <div className="text-sm font-semibold text-text-primary">
                        {event.event_type_display || deviceOperationTypeMap[event.event_type] || 'رویداد دستگاه'}
                      </div>
                      <div className="text-[11px] text-text-muted mt-1 font-mono">
                        {event.event_date ? toJalali(event.event_date) : '—'}
                      </div>
                    </div>
                    <Badge variant={getManagementStatus(event.new_status).variant}>
                      {getManagementStatus(event.new_status).label}
                    </Badge>
                  </div>
                  {(event.previous_status || event.new_status) && (
                    <div className="flex flex-wrap gap-2 mt-2 text-[11px] text-text-muted">
                      {event.previous_status && (
                        <span>وضعیت قبل: {getManagementStatus(event.previous_status).label}</span>
                      )}
                      {event.new_status && (
                        <span>وضعیت بعد: {getManagementStatus(event.new_status).label}</span>
                      )}
                    </div>
                  )}
                  {event.performed_by_name && (
                    <div className="text-xs text-text-secondary mt-2">
                      انجام‌دهنده: {event.performed_by_name}
                    </div>
                  )}
                  {event.reason_display && <div className="text-xs text-text-secondary mt-2">دلیل: {event.reason_display}</div>}
                  {event.description && <div className="text-xs text-text-secondary mt-2 leading-6">{event.description}</div>}
                  {(event.subscription_number || event.organization_name || event.user_name || event.vehicle_plate) && (
                    <div className="flex flex-wrap gap-2 mt-3 text-[11px] text-text-muted">
                      {event.subscription_number && <span>قرارداد: {event.subscription_number}</span>}
                      {event.organization_name && <span>سازمان: {event.organization_name}</span>}
                      {event.user_name && <span>مشتری شخصی: {event.user_name}</span>}
                      {event.branch_name && <span>شعبه: {event.branch_name}</span>}
                      {event.vehicle_plate && <span data-latin-digits="true">خودرو: {event.vehicle_plate}</span>}
                    </div>
                  )}
                </div>
              ))}

              {replacementRelations.length > 0 && (
                <div className="rounded-card border border-border-base bg-bg-base p-4 space-y-3">
                  <div className="text-sm font-semibold text-text-primary">رابطه جایگزینی</div>
                  <div className="space-y-2">
                    {replacementRelations.map((relation) => {
                      const isSource = relation.source_device === historyDevice?.id;
                      return (
                        <div key={relation.id} className="rounded-card border border-border-base bg-bg-surface p-3">
                          <div className="flex items-center justify-between gap-3">
                            <div className="text-xs text-text-secondary">
                              {isSource ? 'این دستگاه جایگزین شده با' : 'این دستگاه جایگزین'}
                            </div>
                            <Badge variant={relation.replacement_type === 'temporary_repair' ? 'warning' : 'brand'}>
                              {deviceReplacementTypeMap[relation.replacement_type] || relation.replacement_type_display || '—'}
                            </Badge>
                          </div>
                          <div className="mt-2 flex items-center justify-between gap-3">
                            <span className="font-mono text-xs text-text-primary">
                              <span data-latin-digits="true">{isSource ? relation.replacement_device_imei : relation.source_device_imei}</span>
                            </span>
                            <span className="text-[11px] text-text-muted">
                              {relation.replacement_date ? toJalali(relation.replacement_date) : '—'}
                            </span>
                          </div>
                          <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px] text-text-secondary">
                            <Badge variant={relation.returned_at ? 'success' : relation.replacement_type === 'temporary_repair' ? 'warning' : 'brand'}>
                              {relation.returned_at ? 'بازگشت انجام شد' : relation.replacement_type === 'temporary_repair' ? 'در انتظار بازگشت' : 'جایگزینی دائمی'}
                            </Badge>
                            {relation.returned_at && <span>زمان بازگشت: {toJalali(relation.returned_at)}</span>}
                            {relation.returned_by_name && <span>ثبت‌کننده: {relation.returned_by_name}</span>}
                          </div>
                          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-text-secondary">
                            <span>شروع اتصال جایگزین: {relation.replacement_start_date ? toJalali(relation.replacement_start_date) : '—'}</span>
                            <span>پایان اتصال: {relation.replacement_end_date ? toJalali(relation.replacement_end_date) : '—'}</span>
                          </div>
                          {relation.description && (
                            <div className="text-xs text-text-secondary mt-2 leading-6">{relation.description}</div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>
            {isSiteAdmin && (
              <>
                <div className="border-t border-border-base pt-4">
                  {pendingTemporaryReplacements.length > 1 && (
                    <p className="mb-3 text-xs text-warning">
                      برای این دستگاه بیش از یک جایگزینی موقتِ باز ثبت شده است؛ پیش از بازگشت، سوابق باید توسط مدیر سامانه بررسی شود.
                    </p>
                  )}
                  {hasPendingTemporaryReplacement && !canReturnTemporaryReplacement ? (
                    <p className="mb-3 text-xs text-text-muted">
                      {isPendingTemporaryReplacementUnit
                        ? 'این دستگاه جایگزین موقت است؛ تکمیل بازگشت باید از صفحه دستگاه اصلی انجام شود.'
                        : 'تا زمان بررسی و تعیین تکلیف جایگزینی موقتِ باز، عملیات دیگری روی این دستگاه در دسترس نیست.'}
                    </p>
                  ) : (
                  <Form onSubmit={handleDeviceOperation} className="space-y-4">
                    {operationTargetsError && (
                      <div role="alert" className="rounded-field border border-warning/30 bg-warning/10 p-3 text-xs text-text-secondary">
                        {getApiErrorMessage(operationTargetsError)}؛ لطفاً مشتری یا نوع عملیات مقصد را دوباره انتخاب کنید.
                      </div>
                    )}
                    <div className="flex items-center gap-2 text-sm font-semibold text-text-primary">
                      <RotateCcw size={16} />عملیات دستگاه
                    </div>
                    <Select
                      label="نوع عملیات"
                      value={operationForm.operation_type}
                      onChange={async (e) => {
                        const value = e.target.value;
                        if (value !== 'transfer_customer') {
                          transferTargetsRequestRef.current += 1;
                        }
                        setOperationForm((current) => ({
                          ...current,
                          operation_type: value,
                          replacement_type: value === 'return_replacement' || value === 'temporary_replacement'
                            ? 'temporary_repair'
                            : value === 'permanent_replacement' ? 'permanent_replacement' : '',
                          replacement_device: value === 'return_replacement' && pendingTemporaryReplacements.length === 1
                            ? pendingTemporaryReplacements[0].replacement_device
                            : '',
                          target_organization: '',
                          target_user: '',
                          target_branch: '',
                          target_vehicle: '',
                          target_subscription: '',
                          reason: value === 'return_to_warehouse' ? 'other' : ['return_for_repair', 'temporary_replacement', 'permanent_replacement'].includes(value) ? 'repair' : current.reason,
                        }));
                        if (['return_for_repair', 'lost', 'temporary_replacement', 'permanent_replacement'].includes(value)) await loadReplacementCandidates();
                        if (['transfer_customer', 'transfer_branch', 'transfer_vehicle'].includes(value)) await loadOperationTargets(value);
                      }}
                      options={hasPendingTemporaryReplacement
                        ? (canReturnTemporaryReplacement
                          ? [{ value: 'return_replacement', label: 'اتمام تعمیر و بازگشت دستگاه جایگزین' }]
                          : [])
                        : [
                            { value: 'return_for_repair', label: 'بازگشت برای تعمیر' },
                            ...(canReturnToWarehouse ? [{ value: 'return_to_warehouse', label: 'بازگشت به انبار سانا' }] : []),
                            ...(canAddFollowUpReplacement ? [
                              { value: 'temporary_replacement', label: 'جایگزینی موقت' },
                              { value: 'permanent_replacement', label: 'تعویض دائمی' },
                            ] : []),
                            { value: 'lost', label: 'گم‌شدن' },
                            { value: 'transfer_customer', label: 'انتقال به مشتری دیگر' },
                            ...(historyDevice.branch ? [{ value: 'transfer_branch', label: 'انتقال بین شعب' }] : []),
                            { value: 'transfer_vehicle', label: historyDevice.vehicle ? 'انتقال به خودروی دیگر' : 'اتصال دستگاه به خودرو' },
                            { value: 'dispose', label: 'امحاء' },
                          ]}
                    />
                    {operationForm.operation_type === 'transfer_customer' && (
                      <div className="space-y-3 rounded-card border border-border-base bg-bg-base p-3">
                        <Select label="سازمان مقصد" placeholder="انتخاب سازمان" value={operationForm.target_organization} onChange={async (e) => {
                          const organizationId = e.target.value;
                          setOperationForm((current) => ({ ...current, target_organization: organizationId, target_user: '', target_vehicle: '', target_subscription: '' }));
                          setOperationTargets((current) => ({ ...current, branches: [], vehicles: [], subscriptions: [] }));
                          await loadOrganizationTransferTargets(organizationId);
                        }} options={operationTargets.organizations.map((item) => ({ value: item.id, label: item.name }))} />
                        <Select label="کاربر شخصی مقصد" placeholder="در صورت انتقال به مشتری شخصی" value={operationForm.target_user} onChange={async (e) => {
                          const userId = e.target.value;
                          setOperationForm((current) => ({ ...current, target_user: userId, target_organization: '', target_vehicle: '', target_subscription: '' }));
                          setOperationTargets((current) => ({ ...current, branches: [], vehicles: [], subscriptions: [] }));
                          await loadPersonalTransferSubscriptions(userId);
                        }} options={operationTargets.users.filter((item) => item.account_type === 'personal').map((item) => ({ value: item.id, label: item.full_name || item.username }))} />
                        {operationForm.target_organization && (
                          <Select label="خودروی مقصد (اختیاری)" placeholder="بدون اتصال به خودرو" value={operationForm.target_vehicle} onChange={(e) => setOperationForm((current) => ({ ...current, target_vehicle: e.target.value }))} options={operationTargets.vehicles.map((item) => ({ value: item.id, label: item.plate }))} />
                        )}
                        <Select label="قرارداد مقصد (الزامی)" required placeholder="انتخاب قرارداد فعال مقصد" value={operationForm.target_subscription} onChange={(e) => setOperationForm((current) => ({ ...current, target_subscription: e.target.value }))} options={operationTargets.subscriptions.map((item) => ({ value: item.id, label: item.contract_number }))} />
                      </div>
                    )}
                    {operationForm.operation_type === 'transfer_branch' && (
                      <div className="space-y-3 rounded-card border border-border-base bg-bg-base p-3">
                        <Select label="شعبه مقصد" required placeholder="انتخاب شعبه فعال مقصد" value={operationForm.target_branch} onChange={(e) => setOperationForm((current) => ({ ...current, target_branch: e.target.value }))} options={operationTargets.branches.filter((item) => String(item.id) !== String(historyDevice.branch)).map((item) => ({ value: item.id, label: item.name }))} />
                        <p className="text-xs text-text-muted">در صورت اتصال خودرو، شعبه خودرو و دستگاه به‌صورت هم‌زمان و اتمیک به شعبه مقصد منتقل می‌شوند.</p>
                      </div>
                    )}
                    {operationForm.operation_type === 'transfer_vehicle' && (
                      <div className="space-y-3 rounded-card border border-border-base bg-bg-base p-3">
                        <Select label="خودروی مقصد" required placeholder="انتخاب خودرو" value={operationForm.target_vehicle} onChange={(e) => setOperationForm((current) => ({ ...current, target_vehicle: e.target.value }))} options={operationTargets.vehicles.map((item) => ({ value: item.id, label: `${item.plate}${item.branch_name ? ` — ${item.branch_name}` : ' — بدون شعبه'}` }))} />
                        <p className="text-xs text-text-muted">شعبه دستگاه پس از اتصال، مطابق شعبه خودروی مقصد تنظیم می‌شود. فقط خودروهای آزاد و متعلق به مشتری فعلی قابل انتخاب هستند؛ شعبه خودرو نیز باید فعال باشد.</p>
                      </div>
                    )}
                    {operationForm.operation_type === 'return_replacement' && (
                      <div className="space-y-3 rounded-card border border-border-base bg-bg-base p-3">
                        <Select
                          label="دستگاه جایگزین در حال بازگشت"
                          required
                          value={operationForm.replacement_device}
                          onChange={(e) => setOperationForm((current) => ({ ...current, replacement_device: e.target.value }))}
                          options={pendingTemporaryReplacements.map((relation) => ({
                            value: relation.replacement_device,
                            label: relation.replacement_device_imei,
                          }))}
                        />
                        <p className="text-xs text-text-muted">
                          در صورت معتبر بودن قرارداد و آزاد بودن محل قبلی، دستگاه اصلی به همان مشتری و محل بازمی‌گردد؛ در غیر این صورت هر دو دستگاه به انبار سانا منتقل می‌شوند تا دستگاهی به قرارداد منقضی یا مقصد نامعتبر متصل نماند.
                        </p>
                      </div>
                    )}
                    {operationNeedsReplacement && (
                      <div className="space-y-3 rounded-card border border-border-base bg-bg-base p-3">
                        <div className="flex items-center justify-between gap-3">
                          <span className="text-xs font-medium text-text-secondary">جایگزین</span>
                          <Button type="button" size="sm" variant="secondary" icon={Plus} onClick={() => { loadReplacementCandidates(); setReplacementModalOpen(true); }}>افزودن دستگاه جدید</Button>
                        </div>
                        {replacementCandidatesError && <ErrorState error={replacementCandidatesError} onRetry={loadReplacementCandidates} compact />}
                        <Select label="دستگاه جایگزین" placeholder="بدون جایگزین" value={operationForm.replacement_device} onChange={(e) => setOperationForm((current) => ({ ...current, replacement_device: e.target.value, replacement_type: current.replacement_type || 'temporary_repair' }))} options={replacementCandidates.map((item) => ({ value: item.id, label: item.imei + ' — ' + (item.device_model_manufacturer || '') + ' ' + (item.device_model_name || '') }))} />
                        {operationNeedsReplacementType && <Select label="نوع جایگزینی" required value={operationForm.replacement_type} onChange={(e) => setOperationForm((current) => ({ ...current, replacement_type: e.target.value }))} options={[{ value: 'temporary_repair', label: 'جایگزینی موقت برای تعمیر' }, { value: 'permanent_replacement', label: 'تعویض دائمی' }]} />}
                      </div>
                    )}
                    <Select label="دلیل" value={operationForm.reason} onChange={(e) => setOperationForm({ ...operationForm, reason: e.target.value })} options={[{ value: 'repair', label: 'تعمیر' }, { value: 'replacement', label: 'تعویض' }, { value: 'defective', label: 'خرابی' }, { value: 'other', label: 'سایر' }]} />
                    <Input label="شرح" value={operationForm.description} onChange={(e) => setOperationForm({ ...operationForm, description: e.target.value })} placeholder="شرح کامل عملیات..." />
                    <div className="flex justify-end"><Button type="submit" disabled={operationSaving || (operationForm.operation_type === 'transfer_customer' && (Boolean(operationForm.target_organization) === Boolean(operationForm.target_user) || !operationForm.target_subscription)) || (operationForm.operation_type === 'transfer_branch' && !operationForm.target_branch) || (operationForm.operation_type === 'transfer_vehicle' && !operationForm.target_vehicle) || (operationForm.operation_type === 'return_replacement' && !operationForm.replacement_device)}>{operationSaving ? 'در حال ثبت...' : 'ثبت عملیات'}</Button></div>
                  </Form>
                  )}
                </div>
                <AddDeviceModal open={replacementModalOpen} onClose={() => setReplacementModalOpen(false)} onSuccess={handleReplacementCreated} />
              </>
            )}

          </>
        )}
      </div>
    </Modal>
  );
}

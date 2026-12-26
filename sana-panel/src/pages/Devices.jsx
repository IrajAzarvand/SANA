import Form from '../components/Form.jsx';
import { useState, useMemo, useCallback, useEffect, useRef } from 'react';
import { formatJalaliDate, formatJalaliDateTime, todayGregorian } from '../utils/dateUtils';
import {
  Search, Plus, Cpu, Pencil, Archive, RotateCcw, Hash, Phone, History, Activity, Package, Truck, Wifi, WifiOff, MapPin, CarFront, Clock3, RefreshCw, GitBranch,
} from 'lucide-react';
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
import AddDeviceModal, { SearchablePicker } from '../components/AddDeviceModal';
import DeviceHistoryModal from '../components/DeviceHistoryModal';
import JalaliDatePicker from '../components/JalaliDatePicker';
import { useAuth } from '../context/AuthContext';
import { useSearchParams } from 'react-router-dom';
import { devicesAPI, deviceModelsAPI } from '../api/services/fleet';
import { branchesAPI, organizationsAPI } from '../api/services/organizations';
import { subscriptionsAPI } from '../api/services/subscriptions';
import { useApi } from '../hooks/useApi';
import { fetchAllPages } from '../utils/fetchAllPages';
import { managementStatusMap, getManagementStatus } from '../utils/deviceStatus';
import { getListEmptyState } from '../utils/listEmptyState';
import { getApiErrorMessage, getApiErrorMessages } from '../utils/apiErrorMessage.js';

const protocolLabelMap = {
  teltonika: 'Teltonika',
  gt06: 'GT06',
  gl100: 'GL100',
  gl200: 'GL200',
  suntech: 'Suntech',
  meitrack: 'Meitrack',
  ruptela: 'Ruptela',
  topflytech: 'TopFlyTech',
  atrack: 'ATrack',
  'hq*': 'HQ',
};

const formatReceivedAt = (value) => value ? formatJalaliDateTime(value) : 'هنوز داده‌ای دریافت نشده';

const hasDeviceModel = (device) => Boolean(
  device.device_model_manufacturer && device.device_model_name
);

const formatDeviceModel = (device) => (
  hasDeviceModel(device)
    ? `${device.device_model_manufacturer} - ${device.device_model_name}`
    : 'نامشخص'
);

const getDeviceProtocol = (device) => device.traccar_protocol || device.protocol || '';

const DeviceModelCell = ({ device }) => {
  const reportedProtocol = getDeviceProtocol(device);
  const protocolTooltip = reportedProtocol
    ? `پروتکل گزارش‌شده توسط Traccar: ${formatProtocol(reportedProtocol)}`
    : 'پروتکل هنوز از Traccar گزارش نشده است';

  return (
    <div className="flex flex-col items-start gap-1">
      <span
        title={protocolTooltip}
        className={`cursor-help ${hasDeviceModel(device)
          ? 'text-xs font-medium text-text-primary'
          : 'text-xs text-text-muted'}`}
      >
        {formatDeviceModel(device)}
      </span>
      <span className="text-[10px] text-text-muted">
        پروتکل: {reportedProtocol ? formatProtocol(reportedProtocol) : 'هنوز گزارش نشده'}
      </span>
    </div>
  );
};

const formatProtocol = (protocol) => (
  protocolLabelMap[(protocol || '').toLowerCase()] || protocol
);

export default function Devices() {
  const { isPersonal } = useAuth();
  return (
    <div className="space-y-4">
      <header className="flex shrink-0 items-center gap-3">
        <div className="min-w-0">
          <h1 className="text-base font-semibold text-text-primary sm:text-lg">{isPersonal ? "دستگاه‌های من" : "دستگاه‌ها"}</h1>
          <p className="mt-0.5 text-[11px] text-text-muted sm:text-xs">
            {isPersonal ? "وضعیت ارتباط، اطلاعات و سوابق دستگاه‌های شما" : "ثبت، جستجو و مدیریت دستگاه‌های GPS"}
          </p>
        </div>
      </header>
      <DevicesTab />
    </div>
  );
}

/* ═══════════════════════════════════════════════
   تب ۱ — دستگاه‌ها
   ═══════════════════════════════════════════════ */

function DevicesTab() {
  const [search, setSearch] = useState('');
  const [filterStatus, setFilterStatus] = useState('');
  const [connectionFilter, setConnectionFilter] = useState('');
  const [connectionPositions, setConnectionPositions] = useState([]);
  const [connectionAvailable, setConnectionAvailable] = useState(null);
  const [filterWarehouse, setFilterWarehouse] = useState('');
  const [filterActive, setFilterActive] = useState('');
  const [filterOrganization, setFilterOrganization] = useState('');
  const [filterBranch, setFilterBranch] = useState('');
  const [organizationOptions, setOrganizationOptions] = useState([]);
  const [showArchived, setShowArchived] = useState(false);
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [addModalOpen, setAddModalOpen] = useState(false);
  const [editingDevice, setEditingDevice] = useState(null);
  const [editModalOpen, setEditModalOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editForm, setEditForm] = useState({ imei: '', sim_number: '', manufacturer: '', device_model: '' });
  const [models, setModels] = useState([]);
  const [modelsLoaded, setModelsLoaded] = useState(false);
  const [modelsLoadError, setModelsLoadError] = useState('');
  const [modelsRetry, setModelsRetry] = useState(0);
  const loadingModels = editModalOpen && !modelsLoaded && !modelsLoadError;
  const [editError, setEditError] = useState('');
  const [editModelLoaded, setEditModelLoaded] = useState(false);
  const [deviceHistoryId, setDeviceHistoryId] = useState(null);
  const [vehicleAssignmentDevice, setVehicleAssignmentDevice] = useState(null);
  const [branchModalDevice, setBranchModalDevice] = useState(null);
  const [branchModalValue, setBranchModalValue] = useState('');
  const [branchEndDate, setBranchEndDate] = useState('');
  const [branchOptions, setBranchOptions] = useState([]);
  const [branchLoading, setBranchLoading] = useState(true);
  const [branchSaving, setBranchSaving] = useState(false);
  const [branchError, setBranchError] = useState('');
  const [branchLoadError, setBranchLoadError] = useState('');
  const [contractAssignmentDevice, setContractAssignmentDevice] = useState(null);
  const [contractOptions, setContractOptions] = useState([]);
  const [contractOptionsLoading, setContractOptionsLoading] = useState(false);
  const [contractOptionsError, setContractOptionsError] = useState('');
  const [contractAssignmentDetails, setContractAssignmentDetails] = useState(null);
  const [contractDetailsLoading, setContractDetailsLoading] = useState(false);
  const [contractAssignmentForm, setContractAssignmentForm] = useState({
    subscription: '',
    branch_id: '',
    start_date: '',
    end_date: '',
  });
  const [contractBranches, setContractBranches] = useState([]);
  const [contractBranchesLoading, setContractBranchesLoading] = useState(false);
  const [contractBranchesError, setContractBranchesError] = useState('');
  const [contractAssignmentSaving, setContractAssignmentSaving] = useState(false);
  const [contractAssignmentError, setContractAssignmentError] = useState('');
  const contractBranchRequestRef = useRef(0);

  const { isSiteAdmin, isMainUser, isPersonal } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  const fetchDevices = useCallback(async () => {
    const params = { page_size: 200 };
    if (!isPersonal && debouncedSearch) params.search = debouncedSearch;
    if (isSiteAdmin && showArchived) params.archived = 'true';
    if (isSiteAdmin && filterStatus) params.management_status = filterStatus;
    if (isSiteAdmin && filterWarehouse) {
      params.in_warehouse = filterWarehouse === 'yes' ? 'true' : 'false';
    }
    if (isSiteAdmin && filterActive) {
      params.active = filterActive === 'active' ? 'true' : 'false';
    }
    if (isSiteAdmin && filterOrganization) params.organization = filterOrganization;
    if ((isSiteAdmin || isMainUser) && filterBranch) params.branch = filterBranch;
    return fetchAllPages(devicesAPI.list, params);
  }, [
    isPersonal,
    isSiteAdmin,
    isMainUser,
    showArchived,
    debouncedSearch,
    filterStatus,
    filterWarehouse,
    filterActive,
    filterOrganization,
    filterBranch,
  ]);

  const { data: devices, loading, error, refreshError, refetch } = useApi(
    fetchDevices,
    [fetchDevices],
    { keepDataOnRefetch: true },
  );

  useEffect(() => {
    if (!isSiteAdmin) return undefined;
    let cancelled = false;
    fetchAllPages(organizationsAPI.list)
      .then((rows) => {
        if (!cancelled) setOrganizationOptions(rows);
      })
      .catch((err) => {
        if (!cancelled) {
          console.error('Unable to load organizations for device filters:', err);
        }
      });
    return () => { cancelled = true; };
  }, [isSiteAdmin]);

  useEffect(() => {
    if (!contractAssignmentDevice) return undefined;
    let cancelled = false;
    fetchAllPages(subscriptionsAPI.list, { page_size: 200 })
      .then((rows) => {
        if (cancelled) return;
        setContractOptions(rows.filter((item) => (
          ['active', 'pending'].includes(item.status)
        )));
      })
      .catch((err) => {
        if (!cancelled) {
          console.error('Unable to load contracts for device assignment:', err);
          setContractOptionsError('دریافت فهرست قراردادها ناموفق بود.');
        }
      })
      .finally(() => {
        if (!cancelled) setContractOptionsLoading(false);
      });
    return () => { cancelled = true; };
  }, [contractAssignmentDevice]);


  useEffect(() => {
    if (!isMainUser && !isSiteAdmin) return undefined;
    let cancelled = false;
    fetchAllPages(branchesAPI.list)
      .then((rows) => {
        if (cancelled) return;
        setBranchOptions(rows.filter((branch) => branch.status === 'active'));
      })
      .catch((err) => {
        if (!cancelled) {
          console.error('Unable to load organization branches:', err);
          setBranchLoadError('دریافت فهرست شعبه‌ها ناموفق بود.');
        }
      })
      .finally(() => {
        if (!cancelled) setBranchLoading(false);
      });
    return () => { cancelled = true; };
  }, [isMainUser, isSiteAdmin]);

  // Keep the device table current while it is open; pause background polling
  // when the browser tab is hidden to avoid unnecessary API traffic.
  useEffect(() => {
    let cancelled = false;
    let timer = null;

    const poll = async () => {
      if (!cancelled && document.visibilityState === 'visible') {
        try {
          await refetch();
        } catch {
          // useApi stores the error; the next poll will retry automatically.
        }
      }
      if (!cancelled) timer = window.setTimeout(poll, 30000);
    };

    timer = window.setTimeout(poll, 30000);
    return () => {
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
    };
  }, [refetch]);
  useEffect(() => {
    if (isPersonal) return undefined;
    let cancelled = false;
    let timer = null;
    const poll = async () => {
      try {
        const rows = await devicesAPI.mapPositions();
        if (!cancelled) {
          setConnectionPositions(Array.isArray(rows) ? rows : []);
          setConnectionAvailable(true);
        }
      } catch (err) {
        if (!cancelled) {
          console.error('Unable to load device connection status:', err);
          setConnectionAvailable(false);
          setConnectionPositions([]);
        }
      } finally {
        if (!cancelled) timer = window.setTimeout(poll, 15000);
      }
    };
    poll();
    return () => {
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
    };
  }, [isPersonal]);

  const connectionByDevice = useMemo(
    () => new Map(connectionPositions.map((row) => [Number(row.device_id), row])),
    [connectionPositions],
  );
  const connectionStatusFor = useCallback((device) => {
    if (connectionAvailable !== true) return 'unknown';
    const status = connectionByDevice.get(Number(device.id))?.status;
    if (status === 'moving' || status === 'stopped') return 'online';
    return status === 'offline' ? 'offline' : 'unknown';
  }, [connectionAvailable, connectionByDevice]);

  const connectionStatusMap = {
    online: { label: 'آنلاین', variant: 'success' },
    offline: { label: 'آفلاین', variant: 'danger' },
    unknown: { label: 'نامشخص', variant: 'neutral' },
  };
  const filtered = (devices || []).filter((device) => (
    !connectionFilter || connectionStatusFor(device) === connectionFilter
  ));

  const deviceBranchFilterOptions = useMemo(() => {
    const scopedBranches = isSiteAdmin && filterOrganization
      ? branchOptions.filter((branch) => String(branch.organization) === String(filterOrganization))
      : branchOptions;
    return [
      { value: '', label: 'همه شعبه‌ها' },
      ...scopedBranches.map((branch) => ({ value: String(branch.id), label: branch.name })),
    ];
  }, [branchOptions, filterOrganization, isSiteAdmin]);

  const availableBranchOptions = useMemo(() => {
    if (!branchModalDevice?.subscription_organization_id) return [];
    return branchOptions.filter((branch) => (
      String(branch.organization) === String(branchModalDevice.subscription_organization_id)
    ));
  }, [branchOptions, branchModalDevice]);

  const statusOptions = useMemo(() => {
    return Object.entries(managementStatusMap).filter(([value]) => !['sold', 'retired'].includes(value)).map(([value, { label }]) => ({
      value, label,
    }));
  }, []);

  useEffect(() => {
    if (!editModalOpen || modelsLoaded) return undefined;
    let cancelled = false;
    fetchAllPages(deviceModelsAPI.list)
      .then((data) => {
        if (cancelled) return;
        setModels(data);
        setModelsLoadError('');
        setModelsLoaded(true);
      })
      .catch(() => {
        if (!cancelled) setModelsLoadError('دریافت فهرست برندها و مدل‌ها ناموفق بود.');
      });
    return () => { cancelled = true; };
  }, [editModalOpen, modelsLoaded, modelsRetry]);

  const retryModelsLoad = () => {
    setModelsLoadError('');
    setModelsRetry((attempt) => attempt + 1);
  };

  const brandOptions = useMemo(() => {
    return [...new Set(models.map((model) => model.manufacturer))]
      .sort((a, b) => a.localeCompare(b))
      .map((manufacturer) => ({ value: manufacturer, label: manufacturer }));
  }, [models]);

  // With a brand selected, limit models to that brand; otherwise show every model
  // so the user can pick by model name first and have the brand filled in.
  const filteredModels = useMemo(() => {
    const list = editForm.manufacturer
      ? models.filter((model) => model.manufacturer === editForm.manufacturer)
      : models;
    return list
      .sort((a, b) => {
        const byName = a.name.localeCompare(b.name);
        return byName !== 0 ? byName : a.manufacturer.localeCompare(b.manufacturer);
      })
      .map((model) => ({
        value: String(model.id),
        label: editForm.manufacturer ? model.name : `${model.name} — ${model.manufacturer}`,
      }));
  }, [models, editForm.manufacturer]);

  const selectedModel = models.find((model) => String(model.id) === editForm.device_model);

  const handleEditBrandChange = (manufacturer) => {
    setEditForm((prev) => {
      const current = models.find((model) => String(model.id) === prev.device_model);
      const keepModel = current && (!manufacturer || current.manufacturer === manufacturer);
      return {
        ...prev,
        manufacturer,
        device_model: keepModel ? prev.device_model : '',
      };
    });
  };

  const handleEditModelChange = (device_model) => {
    const model = models.find((item) => String(item.id) === String(device_model));
    setEditForm((prev) => ({
      ...prev,
      device_model,
      manufacturer: model?.manufacturer || prev.manufacturer,
    }));
  };

  const handleEditSubmit = async (e) => {
    e.preventDefault();
    setEditError('');
    setSaving(true);
    try {
      const payload = {
        sim_number: editForm.sim_number.trim(),
      };
      // If detail loading failed, do not accidentally clear the existing model.
      // A selected replacement is still safe to submit explicitly.
      if (editForm.device_model) {
        payload.device_model = Number(editForm.device_model);
      } else if (editModelLoaded) {
        payload.device_model = null;
      }
      await devicesAPI.update(editingDevice.id, payload);
      setEditModalOpen(false);
      setEditingDevice(null);
      await refetch();
    } catch (err) {
      console.error('Error updating device:', err);
      setEditError(getApiErrorMessages(err).join('\n'));
    } finally {
      setSaving(false);
    }
  };

  const handleEdit = async (device) => {
    setEditError('');
    setModelsLoadError('');
    setEditModelLoaded(false);
    setEditingDevice(device);
    setEditForm({
      imei: device.imei || '',
      sim_number: device.sim_number || '',
      manufacturer: device.device_model_manufacturer || '',
      device_model: '',
    });
    try {
      // The list serializer does not expose the related model ID; fetch detail
      // so models filled automatically from Traccar remain editable here.
      const detail = await devicesAPI.get(device.id);
      setEditingDevice(detail);
      setEditModelLoaded(true);
      setEditForm({
        imei: detail.imei || '',
        sim_number: detail.sim_number || '',
        manufacturer: detail.device_model_manufacturer || device.device_model_manufacturer || '',
        device_model: detail.device_model ? String(detail.device_model) : '',
      });
    } catch (err) {
      console.error('Error loading device details for editing:', err);
      // Keep the list values available if detail retrieval temporarily fails.
    }
    setEditModalOpen(true);
  };

  const openBranchModal = (device) => {
    setBranchModalDevice(device);
    setBranchModalValue(device.branch ? String(device.branch) : '');
    setBranchEndDate('');
    setBranchError('');
  };

  const closeBranchModal = () => {
    if (branchSaving) return;
    setBranchModalDevice(null);
    setBranchError('');
  };

  const handleBranchSubmit = async (event) => {
    event.preventDefault();
    if (!branchModalDevice) return;
    const isCurrentlyAssigned = Boolean(branchModalDevice.branch);
    if (!isCurrentlyAssigned && !branchModalValue) {
      setBranchError('لطفاً یک شعبه فعال انتخاب کنید.');
      return;
    }
    const payload = {
      branch_id: branchModalValue ? Number(branchModalValue) : null,
    };
    if (isSiteAdmin && branchEndDate) payload.end_date = branchEndDate;
    setBranchSaving(true);
    setBranchError('');
    try {
      if (isCurrentlyAssigned) {
        await devicesAPI.changeBranch(branchModalDevice.id, payload);
      } else {
        await devicesAPI.assignBranch(branchModalDevice.id, payload);
      }
      setBranchModalDevice(null);
      try {
        await refetch();
      } catch (refreshError) {
        console.error('Branch assignment saved, but device list refresh failed:', refreshError);
      }
    } catch (err) {
      const data = err.response?.data;
      const detail = data?.detail || Object.values(data || {}).flat().filter(Boolean).join(' ');
      setBranchError(detail || 'ذخیره تخصیص شعبه ناموفق بود. لطفاً دوباره تلاش کنید.');
    } finally {
      setBranchSaving(false);
    }
  };

  const openContractAssignmentModal = (device) => {
    setContractAssignmentDevice(device);
    setContractOptions([]);
    setContractOptionsLoading(true);
    setContractOptionsError('');
    setContractAssignmentDetails(null);
    setContractDetailsLoading(false);
    setContractBranches([]);
    setContractBranchesLoading(false);
    setContractBranchesError('');
    setContractAssignmentForm({
      subscription: '',
      branch_id: '',
      start_date: '',
      end_date: '',
    });
    setContractAssignmentError('');
  };

  const handleAssignmentContractChange = async (subscriptionId) => {
    const requestId = ++contractBranchRequestRef.current;
    const selected = contractOptions.find((item) => String(item.id) === String(subscriptionId));
    setContractAssignmentForm({
      subscription: subscriptionId,
      branch_id: '',
      start_date: selected?.start_date || '',
      end_date: selected?.end_date || '',
    });
    setContractAssignmentDetails(null);
    setContractDetailsLoading(false);
    setContractBranches([]);
    setContractBranchesLoading(false);
    setContractBranchesError('');
    setContractAssignmentError('');
    if (!selected) return;

    let contract;
    setContractDetailsLoading(true);
    try {
      // The paginated contract list intentionally omits organization IDs and
      // organization status. Fetch the full record before loading its branches.
      contract = await subscriptionsAPI.get(selected.id);
      if (requestId !== contractBranchRequestRef.current) return;
      if (!['active', 'pending'].includes(contract.status)) {
        setContractAssignmentError('این قرارداد دیگر فعال یا در انتظار شروع نیست.');
        return;
      }
      if (contract.customer_type === 'organization' && contract.organization_status === 'archived') {
        setContractAssignmentError('سازمان این قرارداد بایگانی شده و امکان تخصیص دستگاه ندارد.');
        return;
      }
      setContractAssignmentDetails(contract);
    } catch (err) {
      if (requestId === contractBranchRequestRef.current) {
        console.error('Unable to load contract details for device assignment:', err);
        setContractAssignmentError(
          getApiErrorMessages(err).join('\\n') || 'دریافت اطلاعات قرارداد ناموفق بود.',
        );
      }
      return;
    } finally {
      if (requestId === contractBranchRequestRef.current) {
        setContractDetailsLoading(false);
      }
    }

    if (requestId !== contractBranchRequestRef.current || contract.customer_type !== 'organization') return;
    if (!contract.organization) {
      setContractAssignmentError('سازمان قرارداد مشخص نیست؛ امکان دریافت فهرست شعب وجود ندارد.');
      return;
    }

    setContractBranchesLoading(true);
    try {
      const rows = await fetchAllPages(branchesAPI.list, {
        organization: contract.organization,
        page_size: 200,
      });
      if (requestId === contractBranchRequestRef.current) {
        setContractBranches(rows.filter((item) => item.status === 'active'));
      }
    } catch (err) {
      if (requestId === contractBranchRequestRef.current) {
        console.error('Unable to load branches for contract assignment:', err);
        setContractBranchesError('دریافت فهرست شعب سازمان ناموفق بود؛ می‌توانید دستگاه را بدون شعبه به سازمان اختصاص دهید.');
      }
    } finally {
      if (requestId === contractBranchRequestRef.current) {
        setContractBranchesLoading(false);
      }
    }
  };

  const closeContractAssignmentModal = () => {
    if (contractAssignmentSaving) return;
    contractBranchRequestRef.current += 1;
    setContractAssignmentDevice(null);
    setContractAssignmentError('');
  };

  const handleContractAssignmentSubmit = async (event) => {
    event.preventDefault();
    if (!contractAssignmentDevice || !contractAssignmentDetails) return;
    const { start_date: startDate, end_date: endDate } = contractAssignmentForm;
    if (!startDate || !endDate || startDate > endDate) {
      setContractAssignmentError('بازه تاریخ اختصاص دستگاه نامعتبر است.');
      return;
    }
    setContractAssignmentSaving(true);
    setContractAssignmentError('');
    try {
      await subscriptionsAPI.modify(contractAssignmentDetails.id, {
        contract_changes: {},
        customer_changes: {},
        remove_device_ids: [],
        add_devices: [{
          device_id: contractAssignmentDevice.id,
          start_date: startDate,
          end_date: endDate,
          branch_id: contractAssignmentDetails.customer_type === 'organization'
            ? (contractAssignmentForm.branch_id ? Number(contractAssignmentForm.branch_id) : null)
            : null,
        }],
      });
      contractBranchRequestRef.current += 1;
      setContractAssignmentDevice(null);
      try {
        await refetch();
      } catch (refreshError) {
        console.error('Contract assignment saved, but device list refresh failed:', refreshError);
      }
    } catch (err) {
      console.error('Error assigning device to contract:', err);
      setContractAssignmentError(getApiErrorMessages(err).join('\n') || 'اختصاص دستگاه به قرارداد ناموفق بود.');
    } finally {
      setContractAssignmentSaving(false);
    }
  };

  const handleArchive = async (device) => {
    if (!window.confirm(`دستگاه ${device.imei} بایگانی می‌شود. سوابق آن حفظ خواهد شد و تا زمان بازگردانی قابل تخصیص یا استفاده عملیاتی نیست. ادامه می‌دهید؟`)) return;
    const confirmedImei = window.prompt(`برای تأیید بایگانی، IMEI دستگاه را دقیقاً وارد کنید:\n${device.imei}`);
    if (confirmedImei === null || confirmedImei.trim() !== device.imei) {
      alert('IMEI واردشده مطابقت ندارد؛ بایگانی انجام نشد.');
      return;
    }
    try {
      await devicesAPI.archive(device.id, confirmedImei.trim());
      await refetch();
    } catch (err) {
      alert(getApiErrorMessage(err));
    }
  };

  const handleRestore = async (device) => {
    if (!window.confirm(`دستگاه ${device.imei} از بایگانی خارج شود؟ پس از بازگردانی امکان تخصیص مجدد آن وجود خواهد داشت.`)) return;
    try {
      await devicesAPI.restore(device.id);
      await refetch();
    } catch (err) {
      alert(err.response?.data?.detail || 'بازگردانی دستگاه ناموفق بود.');
    }
  };

  const focusRelatedDevice = (imei) => {
    if (!imei) return;
    setFilterStatus('');
    setFilterWarehouse('');
    setSearch(imei);
  };

  const getMenuItems = (device) => {
    const items = [];

    if ((isMainUser || isSiteAdmin) && device.subscription_id && device.subscription_organization_id) {
      items.push({
        label: device.branch ? 'تغییر یا خروج از شعبه' : 'تخصیص به شعبه',
        icon: GitBranch,
        onClick: () => openBranchModal(device),
      });
    }

    if (isSiteAdmin && !device.is_archived) {
      items.push({
        label: 'اختصاص به قرارداد',
        icon: Package,
        onClick: () => openContractAssignmentModal(device),
      });
    }

    if ((isSiteAdmin || isMainUser) && !device.is_archived && device.subscription_id) {
      items.push({
        label: 'اختصاص خودرو',
        icon: CarFront,
        onClick: () => setVehicleAssignmentDevice(device),
      });
    }

    if (isSiteAdmin) {
      items.push({
        label: 'تاریخچه و رویدادها',
        icon: History,
        onClick: () => setDeviceHistoryId(device.id),
      });
    }

    if (isSiteAdmin) {
      if (device.is_archived) {
        items.push({ label: 'بازگردانی از بایگانی', icon: RotateCcw, onClick: () => handleRestore(device) });
      } else {
        items.push({ label: 'ویرایش', icon: Pencil, onClick: () => handleEdit(device) });
        items.push({ label: 'بایگانی دستگاه', icon: Archive, variant: 'danger', onClick: () => handleArchive(device) });
      }
    }

    return items;
  };

  useEffect(() => {
    const deviceId = Number(searchParams.get('device'));
    const action = searchParams.get('action');
    if (!deviceId || !action || !devices?.length) return;

    const device = devices.find((item) => Number(item.id) === deviceId);
    if (!device) return;

    setSearchParams({}, { replace: true });
    if (action === 'history' && isSiteAdmin) {
      // The URL action intentionally opens a modal after the device list loads.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setDeviceHistoryId(device.id);
    } else if (action === 'edit') {
      handleEdit(device);
    }
  }, [devices, searchParams, setSearchParams, isSiteAdmin]);

  if (loading) return <Card><LoadingSpinner /></Card>;
  if (error) return <Card><ErrorState error={error} onRetry={refetch} /></Card>;
  if (isPersonal) {
    return (
      <div className="space-y-4">
        {refreshError && <ErrorState error={refreshError} onRetry={refetch} compact />}
        <PersonalDevicesView devices={devices || []} onRefresh={refetch} />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {refreshError && <ErrorState error={refreshError} onRetry={refetch} compact />}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <DeviceMetric label="کل دستگاه‌ها" value={devices.length} icon={Cpu} />
        <DeviceMetric label="مجوز سرویس GPS فعال" value={devices.filter((d) => d.data_active).length} icon={Activity} />
        {isSiteAdmin && <>
          <DeviceMetric label="در انبار" value={devices.filter((d) => d.is_in_warehouse).length} icon={Package} />
          <DeviceMetric label="تخصیص‌یافته" value={devices.filter((d) => !d.is_in_warehouse).length} icon={Truck} />
        </>}
      </div>

      <Card>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-8 xl:items-center">
          <div className="xl:col-span-2">
            <Input
              icon={Search}
              placeholder="جستجوی IMEI، شماره SIM، مدل یا پلاک..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>

          {isSiteAdmin && <div title="شرکت">
            <Select
              value={filterOrganization}
              onChange={(e) => { setFilterOrganization(e.target.value); setFilterBranch(''); }}
              options={[
                { value: '', label: 'همه شرکت‌ها' },
                ...organizationOptions.map((organization) => ({
                  value: String(organization.id),
                  label: organization.name,
                })),
              ]}
            />
          </div>}
          {(isSiteAdmin || isMainUser) && <div title="شعبه">
            <Select
              value={filterBranch}
              onChange={(e) => setFilterBranch(e.target.value)}
              options={deviceBranchFilterOptions}
            />
          </div>}
          <div title="وضعیت اتصال GPS">
            <Select
              value={connectionFilter}
              onChange={(e) => setConnectionFilter(e.target.value)}
              options={[
                { value: '', label: 'همه وضعیت‌های اتصال' },
                { value: 'online', label: 'آنلاین' },
                { value: 'offline', label: 'آفلاین' },
                { value: 'unknown', label: 'نامشخص' },
              ]}
            />
          </div>
          {isSiteAdmin && <div title="وضعیت مدیریتی">
            <Select
              placeholder="همه وضعیت‌ها"
              value={filterStatus}
              onChange={(e) => setFilterStatus(e.target.value)}
              options={statusOptions}
            />
          </div>}
          {isSiteAdmin && <div title="وضعیت بایگانی">
            <Select value={showArchived ? 'archived' : 'active'} onChange={(e) => setShowArchived(e.target.value === 'archived')} options={[{ value: 'active', label: 'دستگاه‌های عادی' }, { value: 'archived', label: 'دستگاه‌های بایگانی‌شده' }]} />
          </div>}
          {isSiteAdmin && <div title="محل استقرار">
            <Select
              value={filterWarehouse}
              onChange={(e) => setFilterWarehouse(e.target.value)}
              options={[
                { value: '', label: 'همه دستگاه‌ها' },
                { value: 'yes', label: 'فقط انبار' },
                { value: 'no', label: 'فقط تخصیص‌یافته' },
              ]}
            />
          </div>}
          {isSiteAdmin && <div title="وضعیت تخصیص به قرارداد">
            <Select
              value={filterActive}
              onChange={(e) => setFilterActive(e.target.value)}
              options={[
                { value: '', label: 'همه وضعیت‌های تخصیص' },
                { value: 'active', label: 'دارای تخصیص فعال' },
                { value: 'inactive', label: 'بدون تخصیص فعال' },
              ]}
            />
          </div>}
        </div>
        <div className="mt-3 flex items-center justify-between border-t border-border-base pt-3 text-[11px] text-text-muted">
          <span>نمایش {filtered.length.toLocaleString('fa-IR')} دستگاه مطابق فیلترها</span>
          {(search || filterStatus || filterWarehouse || filterActive || filterOrganization || filterBranch) && (
            <button
              type="button"
              onClick={() => { setSearch(''); setFilterStatus(''); setFilterWarehouse(''); setFilterActive(''); setFilterOrganization(''); setFilterBranch(''); }}
              className="text-brand-400 transition-colors hover:text-brand-300"
            >
              پاک‌کردن فیلترها
            </button>
          )}
        </div>
      </Card>

      <Card
        title="فهرست دستگاه‌ها"
        subtitle="اطلاعات شناسایی، تخصیص و وضعیت دریافت داده"
        action={
          <div className="flex shrink-0 items-center gap-2">
            <span className="rounded-full bg-bg-base px-2 py-1 text-[11px] text-text-secondary whitespace-nowrap">
              {filtered.length.toLocaleString('fa-IR')} دستگاه
            </span>
            {isSiteAdmin && (
              <Button icon={Plus} onClick={() => setAddModalOpen(true)} size="sm">
                افزودن دستگاه
              </Button>
            )}
          </div>
        }
      >
        {filtered.length === 0 ? (
          <EmptyState
            icon={Cpu}
            {...getListEmptyState({
              entity: 'دستگاهی',
              hasRecords: Boolean(devices?.length),
              hasFilters: Boolean(search.trim() || filterStatus || filterWarehouse || filterActive || filterOrganization || filterBranch || connectionFilter),
              archived: showArchived,
            })}
            action={(search.trim() || filterStatus || filterWarehouse || filterActive || filterOrganization || filterBranch || connectionFilter) ? (
              <Button variant="secondary" size="sm" onClick={() => {
                setSearch('');
                setFilterStatus('');
                setFilterWarehouse('');
                setFilterActive('');
                setFilterOrganization('');
                setFilterBranch('');
                setConnectionFilter('');
              }}>
                پاک کردن جستجو و فیلترها
              </Button>
            ) : null}
          />
        ) : (
          <>
          <div className="grid grid-cols-1 gap-3 lg:hidden">
            {filtered.map((d) => {
              const mgmt = getManagementStatus(d.management_status);
              return (
                <article id={`device-card-${d.id}`} key={d.id} className="rounded-card border border-border-base bg-bg-base p-3">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div data-latin-digits="true" className="flex items-center gap-1.5 font-mono text-sm font-semibold text-text-primary"><Hash size={13} className="text-text-muted" />{d.imei}</div>
                      {d.is_archived && <Badge variant="warning">بایگانی‌شده</Badge>}
                      <div className="mt-2">
                        <DeviceModelCell device={d} />
                      </div>
                    </div>
                    <ActionMenu items={getMenuItems(d)} />
                  </div>
                  <div className="mt-3 grid grid-cols-2 gap-x-3 gap-y-3 border-t border-border-base pt-3 text-xs">
                    <div><div className="text-text-muted">SIM</div><div data-latin-digits="true" className="mt-1 font-mono text-text-primary">{d.sim_number || '—'}</div></div>
                    {isSiteAdmin && <div><div className="text-text-muted">مشتری</div><div className="mt-1 text-text-primary">{d.customer_name || (d.is_in_warehouse ? 'در انبار' : 'نامشخص')}</div></div>}
                    <div>
                      <div className="text-text-muted">قرارداد مرتبط</div>
                      <div className="mt-1 font-mono text-text-primary">{d.subscription_number || '—'}</div>
                      {d.subscription_number && <div className="mt-1 text-[11px] text-text-muted">اعتبار اتصال: {formatJalaliDate(d.subscription_start_date) || '—'} تا {formatJalaliDate(d.subscription_end_date) || '—'}</div>}
                    </div>
                    <div><div className="text-text-muted">نوع ارتباط</div><div className="mt-1 text-text-primary">{d.subscription_device_type_display || '—'}</div></div>
                    <div><div className="text-text-muted">خودرو</div><div data-latin-digits="true" className="mt-1 font-mono text-text-primary">{d.vehicle_plate || '—'}</div></div>
                    {!isPersonal && <>
                      <div><div className="text-text-muted">شرکت</div><div className="mt-1 text-text-primary">{d.organization_name || '—'}</div></div>
                      <div><div className="text-text-muted">شعبه</div><div className="mt-1 text-text-primary">{d.branch_name || 'بدون شعبه'}</div></div>
                    </>}
                    {isSiteAdmin && <div><div className="text-text-muted">وضعیت مدیریتی</div><div className="mt-1"><Badge variant={mgmt.variant}>{mgmt.label}</Badge></div></div>}
                    <div><div className="text-text-muted">وضعیت اتصال</div><div className="mt-1"><Badge variant={connectionStatusMap[connectionStatusFor(d)].variant}>{connectionStatusMap[connectionStatusFor(d)].label}</Badge></div></div>
                    <div><div className="text-text-muted">آخرین دریافت GPS</div><div className="mt-1 text-text-primary">{formatReceivedAt(d.last_data_received_at)}</div></div>
                    <div><div className="text-text-muted">مجوز سرویس GPS</div><div className="mt-1"><span title={!d.data_active ? (d.data_inactive_reason || 'علت غیرفعال بودن مشخص نیست') : undefined}>
                        <Badge variant={d.data_active ? 'success' : 'neutral'}>{d.data_active ? 'سرویس فعال' : 'سرویس غیرفعال'}</Badge>
                      </span></div></div>
                    {d.replacement_device_imei && <div className="col-span-2"><div className="text-text-muted">دستگاه مرتبط</div><button data-latin-digits="true" type="button" onClick={() => focusRelatedDevice(d.replacement_device_imei)} className="mt-1 text-brand-400">{d.replacement_device_imei}</button></div>}
                  </div>
                </article>
              );
            })}
          </div>
          <div className="hidden w-full min-w-0 overflow-x-auto lg:block">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border-base bg-bg-base/70">
                  <th className="text-right py-3 px-4 text-[11px] font-semibold text-text-muted whitespace-nowrap">IMEI</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">برند / مدل دستگاه</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">SIM</th>
                  {!isPersonal && (
                    <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">شعبه</th>
                  )}
                  {isSiteAdmin && (
                    <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">مشتری</th>
                  )}
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">قرارداد مرتبط</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">نوع ارتباط</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">خودرو</th>
                  {isSiteAdmin && <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">وضعیت مدیریتی</th>}
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">وضعیت اتصال</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">آخرین دریافت GPS</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">مجوز سرویس GPS</th>
                  <th className="w-12"></th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((d) => {
                  const mgmt = getManagementStatus(d.management_status);
                  return (
                    <tr id={`device-row-${d.id}`} key={d.id} className="border-b border-border-base last:border-0 hover:bg-bg-hover transition-colors">
                      <td className="py-3 px-4">
                        <div data-latin-digits="true" className="flex items-center gap-1.5 font-mono text-xs text-text-primary">
                          <Hash size={12} className="text-text-muted" />
                          {d.imei}
                          {d.is_archived && <span className="mr-2"><Badge variant="warning">بایگانی‌شده</Badge></span>}
                        </div>
                      </td>
                      <td className="py-3 px-4">
                        <DeviceModelCell device={d} />
                      </td>
                      <td className="py-3 px-4">
                        <div data-latin-digits="true" className="flex items-center gap-1.5 font-mono text-xs text-text-secondary">
                          <Phone size={12} className="text-text-muted" />
                          {d.sim_number || '—'}
                        </div>
                      </td>
                      {!isPersonal && (
                        <td className="py-3 px-4 text-xs text-text-secondary">{d.branch_name || 'بدون شعبه'}</td>
                      )}
                      {isSiteAdmin && (
                        <td className="py-3 px-4 text-text-secondary text-xs">
                          {d.customer_name || (
                            <span className="text-text-muted">{d.is_in_warehouse ? 'در انبار' : 'نامشخص'}</span>
                          )}
                        </td>
                      )}
                      <td className="py-3 px-4">
                        {d.subscription_number ? (
                          <>
                            <span className="font-mono text-text-primary text-xs">{d.subscription_number}</span>
                            <div className="mt-1 whitespace-nowrap text-[10px] text-text-muted">{formatJalaliDate(d.subscription_start_date) || '—'} تا {formatJalaliDate(d.subscription_end_date) || '—'}</div>
                          </>
                        ) : (
                          <span className="text-text-muted text-xs">—</span>
                        )}
                      </td>
                       <td className="py-3 px-4">
                         {d.replacement_device_imei ? (
                           <button type="button" onClick={() => focusRelatedDevice(d.replacement_device_imei)} title={d.replacement_relation_direction === 'replaced_by' ? `این دستگاه با IMEI ${d.replacement_device_imei} جایگزین شده است` : `این دستگاه جایگزین IMEI ${d.replacement_device_imei} است`} className="inline-flex items-center rounded-full border border-border-base px-2.5 py-1 text-xs text-text-primary hover:bg-bg-hover hover:border-brand/40 transition-colors cursor-pointer">
                             {d.subscription_device_type_display || 'جایگزین شده'}
                           </button>
                         ) : d.subscription_device_type_display ? (
                           <Badge variant={d.subscription_device_type === 'primary' ? 'info' : d.subscription_device_type === 'temporary_repair' ? 'warning' : d.subscription_device_type === 'permanent_replacement' ? 'brand' : 'neutral'}>
                             {d.subscription_device_type_display}
                           </Badge>
                         ) : (
                           <span className="text-text-muted text-xs">—</span>
                         )}
                       </td>
                       <td className="py-3 px-4">
                         {d.vehicle_plate ? (
                           <span data-latin-digits="true" className="font-mono text-text-primary text-xs">{d.vehicle_plate}</span>
                         ) : (
                           <span className="text-text-muted text-xs">—</span>
                         )}
                       </td>
                      {isSiteAdmin && <td className="py-3 px-4">
                        <Badge variant={mgmt.variant}>{mgmt.label}</Badge>
                      </td>}
                      <td className="py-3 px-4">
                        <Badge variant={connectionStatusMap[connectionStatusFor(d)].variant}>
                          {connectionStatusMap[connectionStatusFor(d)].label}
                        </Badge>
                      </td>
                      <td className="py-3 px-4 text-xs text-text-secondary whitespace-nowrap" title={d.last_data_received_at || ''}>
                        <span className={d.last_data_received_at ? 'text-text-primary' : 'text-text-muted'}>
                          {formatReceivedAt(d.last_data_received_at)}
                        </span>
                      </td>
                      <td className="py-3 px-4">
                        <span title={!d.data_active ? (d.data_inactive_reason || 'علت غیرفعال بودن مشخص نیست') : undefined}>
                          <Badge variant={d.data_active ? 'success' : 'neutral'}>
                            <span className="inline-flex items-center gap-1.5">
                              <Activity size={12} />
                              {d.data_active ? 'سرویس فعال' : 'سرویس غیرفعال'}
                            </span>
                          </Badge>
                        </span>
                      </td>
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

      {isSiteAdmin && <DeviceHistoryModal
        open={Boolean(deviceHistoryId)}
        deviceId={deviceHistoryId}
        onClose={() => setDeviceHistoryId(null)}
        onOperationSaved={refetch}
      />}

      {isSiteAdmin && (
        <Modal
          open={Boolean(contractAssignmentDevice)}
          onClose={closeContractAssignmentModal}
          title="اختصاص دستگاه به قرارداد"
          footer={(
            <>
              <Button variant="secondary" onClick={closeContractAssignmentModal} disabled={contractAssignmentSaving}>
                انصراف
              </Button>
              <Button
                type="submit"
                form="device-contract-assignment-form"
                disabled={contractAssignmentSaving || contractOptionsLoading || contractDetailsLoading || contractBranchesLoading || !contractAssignmentDetails}
              >
                {contractAssignmentSaving ? 'در حال ذخیره...' : 'ثبت تخصیص'}
              </Button>
            </>
          )}
        >
          {contractAssignmentDevice && (
            <Form id="device-contract-assignment-form" onSubmit={handleContractAssignmentSubmit} className="space-y-4">
              <div className="rounded-field border border-border-base bg-bg-subtle p-3 text-xs text-text-secondary">
                <div data-latin-digits="true" className="font-mono text-text-primary">{contractAssignmentDevice.imei}</div>
                <div className="mt-1">انتخاب قرارداد مقصد برای این دستگاه</div>
              </div>
              {contractAssignmentError && (
                <div className="rounded-field border border-danger/30 bg-danger/10 p-3 text-xs text-danger whitespace-pre-line">
                  {contractAssignmentError}
                </div>
              )}
              {contractDetailsLoading && (
                <p className="text-xs text-text-muted">در حال دریافت اطلاعات قرارداد...</p>
              )}
              {contractOptionsError && (
                <div className="rounded-field border border-danger/30 bg-danger/10 p-3 text-xs text-danger">
                  {contractOptionsError}
                </div>
              )}
              <Select
                label="قرارداد"
                value={contractAssignmentForm.subscription}
                onChange={(event) => handleAssignmentContractChange(event.target.value)}
                disabled={contractAssignmentSaving || contractOptionsLoading}
                options={[
                  { value: '', label: contractOptionsLoading ? 'در حال دریافت قراردادها...' : 'انتخاب قرارداد' },
                  ...contractOptions.map((item) => ({
                    value: String(item.id),
                    label: `${item.contract_number} — ${item.customer_name || (item.customer_type === 'personal' ? item.user_name : item.organization_name) || 'مشتری'}`,
                  })),
                ]}
              />
              {!contractOptionsLoading && !contractOptionsError && contractOptions.length === 0 && (
                <p className="text-xs text-warning">قرارداد فعال یا در انتظار شروعی برای تخصیص دستگاه وجود ندارد.</p>
              )}
              {contractAssignmentDetails?.customer_type === 'organization' && (
                <div className="space-y-1.5">
                  <Select
                    label="شعبه (اختیاری)"
                    value={contractAssignmentForm.branch_id}
                    onChange={(event) => setContractAssignmentForm((current) => ({
                      ...current,
                      branch_id: event.target.value,
                    }))}
                    disabled={contractAssignmentSaving || contractBranchesLoading}
                    options={[
                      { value: '', label: 'بدون تخصیص به شعبه؛ دسترسی سازمانی' },
                      ...contractBranches.map((item) => ({
                        value: String(item.id),
                        label: item.name,
                      })),
                    ]}
                  />
                  {contractBranchesLoading && <p className="text-[11px] text-text-muted">در حال دریافت شعب سازمان...</p>}
                  {contractBranchesError && <p className="text-[11px] text-danger">{contractBranchesError}</p>}
                  {!contractBranchesLoading && !contractBranchesError && contractBranches.length === 0 && (
                    <p className="text-[11px] text-text-muted">برای این سازمان شعبه فعالی ثبت نشده است؛ دستگاه به خود سازمان اختصاص می‌یابد.</p>
                  )}
                </div>
              )}
              {contractAssignmentDetails && (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <JalaliDatePicker
                    label="تاریخ شروع تخصیص"
                    value={contractAssignmentForm.start_date}
                    minDate={contractAssignmentDetails.start_date}
                    maxDate={contractAssignmentDetails.end_date}
                    onChange={(value) => setContractAssignmentForm((current) => ({
                      ...current,
                      start_date: value,
                      end_date: current.end_date && value && current.end_date < value ? '' : current.end_date,
                    }))}
                    required
                  />
                  <JalaliDatePicker
                    label="تاریخ پایان تخصیص"
                    value={contractAssignmentForm.end_date}
                    minDate={contractAssignmentForm.start_date || contractAssignmentDetails.start_date}
                    maxDate={contractAssignmentDetails.end_date}
                    onChange={(value) => setContractAssignmentForm((current) => ({
                      ...current,
                      end_date: value,
                    }))}
                    required
                  />
                </div>
              )}
              <p className="text-[11px] leading-6 text-text-muted">
                تاریخ‌های تخصیص باید داخل بازه اعتبار قرارداد باشند. اگر قرارداد سازمانی انتخاب کنید، انتخاب شعبه اختیاری است؛ در صورت خالی ماندن، دستگاه در سطح سازمان در دسترس خواهد بود.
              </p>
            </Form>
          )}
        </Modal>
      )}

      {(isMainUser || isSiteAdmin) && (
        <Modal
          open={Boolean(branchModalDevice)}
          onClose={closeBranchModal}
          title={branchModalDevice?.branch ? 'مدیریت تخصیص شعبه دستگاه' : 'تخصیص دستگاه به شعبه'}
          footer={(
            <>
              <Button variant="secondary" onClick={closeBranchModal} disabled={branchSaving}>انصراف</Button>
              <Button type="submit" form="device-branch-form" disabled={branchSaving || (!branchModalDevice?.branch && (branchLoading || !availableBranchOptions.length))}>
                {branchSaving ? 'در حال ذخیره...' : 'ذخیره تخصیص'}
              </Button>
            </>
          )}
        >
          {branchModalDevice && (
            <Form id="device-branch-form" onSubmit={handleBranchSubmit} className="space-y-4">
              <div className="rounded-field border border-border-base bg-bg-subtle p-3 text-xs text-text-secondary">
                <div data-latin-digits="true" className="font-mono text-text-primary">{branchModalDevice.imei}</div>
                <div className="mt-1">قرارداد: {branchModalDevice.subscription_number || '—'}</div>
              </div>
              {branchError && <div className="rounded-field border border-danger/30 bg-danger/10 p-3 text-xs text-danger">{branchError}</div>}
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-text-secondary">شعبه مقصد</label>
                <Select
                  value={branchModalValue}
                  onChange={(event) => setBranchModalValue(event.target.value)}
                  disabled={branchSaving || (branchLoading && !branchModalDevice.branch)}
                  options={[
                    ...(branchModalDevice.branch ? [{ value: '', label: 'خروج از شعبه و بازگشت به دسترسی سازمانی' }] : [{ value: '', label: 'انتخاب شعبه فعال' }]),
                    ...availableBranchOptions.map((branch) => ({ value: String(branch.id), label: isSiteAdmin && branch.organization_name ? branch.organization_name + ' — ' + branch.name : branch.name })),
                  ]}
                />
                {branchLoading && <p className="text-[11px] text-text-muted">در حال دریافت شعبه‌ها...</p>}
                {branchLoadError && <p className="text-[11px] text-danger">{branchLoadError}</p>}
                {!branchLoading && !branchLoadError && !availableBranchOptions.length && <p className="text-[11px] text-warning">شعبه فعالی برای شرکت مشتری این دستگاه ثبت نشده است.</p>}
              </div>
              {isSiteAdmin && branchModalValue && (
                <JalaliDatePicker
                  label="تاریخ پایان تخصیص به شعبه (اختیاری)"
                  value={branchEndDate}
                  onChange={setBranchEndDate}
                  minDate={todayGregorian()}
                  maxDate={branchModalDevice.subscription_end_date || null}
                  placeholder="بدون محدودیت زمانی"
                />
              )}
              <p className="text-[11px] leading-6 text-text-muted">
                {branchModalDevice.branch
                  ? 'اگر تاریخ پایان را خالی بگذارید، پایان فعلی تخصیص حفظ می‌شود. با انتخاب «خروج از شعبه»، دسترسی شعبه فوراً پایان می‌یابد.'
                  : isSiteAdmin
                    ? 'تخصیص فقط برای قرارداد فعال انجام می‌شود. پس از پایان تاریخ انتخاب‌شده، دسترسی سازمانی دوباره برقرار خواهد شد.'
                    : 'تخصیص دستگاه به شعبه فقط برای قرارداد فعال انجام می‌شود.'}
                {branchModalDevice.vehicle_plate ? ' شعبه خودروی متصل نیز در همین عملیات و به‌صورت هم‌زمان تغییر می‌کند.' : ''}
              </p>
            </Form>
          )}
        </Modal>
      )}

      <DeviceVehicleAssignmentModal
        device={vehicleAssignmentDevice}
        onClose={() => setVehicleAssignmentDevice(null)}
        onSaved={async () => {
          setVehicleAssignmentDevice(null);
          await refetch();
        }}
      />

      {/* مودال افزودن */}
      <AddDeviceModal
        open={addModalOpen}
        onClose={() => setAddModalOpen(false)}
        onSuccess={() => refetch()}
      />

      {/* مودال ویرایش */}
      {isSiteAdmin && (
        <Modal
          open={editModalOpen}
          onClose={() => {
            setEditModalOpen(false);
            setEditingDevice(null);
          }}
          title="ویرایش دستگاه"
          footer={
            <>
              <Button variant="secondary" onClick={() => {
                setEditModalOpen(false);
                setEditingDevice(null);
              }} disabled={saving}>
                انصراف
              </Button>
              <Button type="submit" form="edit-device-form" disabled={saving}>
                {saving ? 'در حال ذخیره...' : 'ذخیره'}
              </Button>
            </>
          }
        >
          <Form id="edit-device-form" onSubmit={handleEditSubmit} className="space-y-4">
            {editError && (
              <div className="bg-danger/10 border border-danger/30 rounded-field p-3">
                <p className="text-xs text-danger whitespace-pre-line">{editError}</p>
              </div>
            )}
            {modelsLoadError && (
              <div className="bg-danger/10 border border-danger/30 rounded-field p-3 space-y-2">
                <p className="text-xs text-danger">{modelsLoadError}</p>
                <Button type="button" size="sm" variant="secondary" onClick={retryModelsLoad}>
                  تلاش دوباره برای دریافت مدل‌ها
                </Button>
              </div>
            )}

            <div className="space-y-1.5">
              <label className="block text-xs font-medium text-text-secondary">شناسه دستگاه (IMEI)</label>
              <div className="flex items-center gap-2 rounded-field border border-border-base bg-bg-subtle px-3 py-2.5">
                <Hash size={16} className="shrink-0 text-text-muted" />
                <span data-latin-digits="true" className="font-mono text-sm text-text-primary" dir="ltr">{editingDevice?.imei || editForm.imei || '—'}</span>
                <span className="mr-auto text-[11px] text-text-muted">ثابت</span>
              </div>
              <p className="text-[11px] text-text-muted">IMEI پس از ثبت دستگاه قابل تغییر نیست؛ این شناسه برای اتصال دستگاه به Traccar استفاده می‌شود.</p>
            </div>

            <SearchablePicker
              label="برند"
              value={editForm.manufacturer}
              onChange={handleEditBrandChange}
              options={brandOptions}
              placeholder={loadingModels ? 'در حال دریافت فهرست...' : 'برای جستجو، نام برند را بنویسید یا از فهرست انتخاب کنید'}
              disabled={loadingModels || !brandOptions.length}
            />

            <SearchablePicker
              label="مدل دستگاه"
              value={editForm.device_model}
              onChange={handleEditModelChange}
              options={filteredModels}
              placeholder={loadingModels ? 'در حال دریافت فهرست...' : 'برای جستجو، نام مدل را بنویسید یا از فهرست انتخاب کنید'}
              disabled={loadingModels || !models.length}
            />

            {selectedModel && (
              <div className="rounded-field border border-border-base bg-bg-subtle p-3 space-y-1">
                <p className="text-sm text-text-primary">پورت پیش‌فرض Traccar: <strong>{selectedModel.port ?? 'نامشخص'}</strong></p>
                <p className="text-xs text-text-secondary">پروتکل کاتالوگ: {formatProtocol(selectedModel.protocol)} · منبع: فهرست رسمی Traccar</p>
                <p className="text-xs text-text-secondary">این پورت، مقدار پیش‌فرض مستندشده است و ممکن است با تنظیمات سرور متفاوت باشد.</p>
              </div>
            )}

            <Input
              label="شماره سیم‌کارت (اختیاری)"
              value={editForm.sim_number}
              onChange={(e) => setEditForm({ ...editForm, sim_number: e.target.value })}
              placeholder="شماره سیم‌کارت را وارد کنید"
              icon={Phone}
              inputMode="tel"
            />

            <div className="bg-info/10 border border-info/30 rounded-field p-3 flex items-start gap-2">
              <Package size={16} className="text-info flex-shrink-0 mt-0.5" />
              <p className="text-xs text-text-secondary leading-relaxed">
                شناسه IMEI پس از ثبت ثابت می‌ماند. برند و مدل از کاتالوگ سانا انتخاب می‌شوند و اطلاعات مدل دستگاه در سانا نگهداری و مدیریت می‌شود.
              </p>
            </div>
          </Form>
        </Modal>
      )}
    </div>
  );
}


function DeviceVehicleAssignmentModal({ device, onClose, onSaved }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [vehicleId, setVehicleId] = useState('');

  useEffect(() => {
    if (!device) {
      setData(null);
      setVehicleId('');
      setError('');
      return undefined;
    }
    let cancelled = false;
    setLoading(true);
    setError('');
    devicesAPI.vehicleAssignment(device.id)
      .then((result) => {
        if (cancelled) return;
        setData(result);
        setVehicleId('');
      })
      .catch((err) => {
        if (!cancelled) setError(getApiErrorMessages(err).join('\n') || 'دریافت خودروهای مجاز ناموفق بود.');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => { cancelled = true; };
  }, [device]);

  const handleSubmit = async () => {
    if (!device || !vehicleId) return;
    const target = data?.available_vehicles?.find((item) => String(item.id) === vehicleId);
    if (!target) return;
    const current = data?.current_vehicle;
    if (current && !window.confirm(
      `این دستگاه با IMEI ${device.imei} اکنون روی خودروی ${current.plate} نصب است.\n\nآیا دستگاه به خودروی ${target.plate} منتقل شود؟\nسابقه اتصال قبلی حفظ خواهد شد و وضعیت دستگاه و دریافت GPS تغییر نمی‌کند.`
    )) return;

    setSaving(true);
    setError('');
    try {
      await devicesAPI.assignVehicle(device.id, {
        vehicle_id: Number(vehicleId),
        ...(current ? { confirm_transfer: true } : {}),
      });
      await onSaved?.();
    } catch (err) {
      setError(getApiErrorMessages(err).join('\n') || 'اختصاص خودرو ناموفق بود.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={Boolean(device)}
      onClose={() => { if (!saving) onClose?.(); }}
      title="اختصاص خودرو"
      footer={(
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>انصراف</Button>
          <Button onClick={handleSubmit} disabled={saving || loading || !vehicleId}>
            {saving ? 'در حال ثبت...' : 'ثبت تخصیص'}
          </Button>
        </>
      )}
    >
      {device && (
        <div className="space-y-4">
          <div className="rounded-field border border-border-base bg-bg-subtle p-3 text-xs text-text-secondary">
            <div className="font-mono text-text-primary" data-latin-digits="true">{device.imei}</div>
            {data?.current_vehicle ? (
              <div className="mt-2">خودروی فعلی: <span className="font-medium text-text-primary" data-latin-digits="true">{data.current_vehicle.plate}</span></div>
            ) : (
              <div className="mt-2">این دستگاه در حال حاضر به خودرویی متصل نیست.</div>
            )}
          </div>
          {error && <div className="rounded-field border border-danger/30 bg-danger/10 p-3 text-xs text-danger whitespace-pre-line">{error}</div>}
          {loading ? (
            <p className="text-xs text-text-muted">در حال دریافت خودروهای مجاز...</p>
          ) : (
            <>
              <Select
                label="خودروی مقصد"
                value={vehicleId}
                onChange={(event) => setVehicleId(event.target.value)}
                disabled={saving || !data?.available_vehicles?.length}
                options={[
                  { value: '', label: 'انتخاب خودرو' },
                  ...(data?.available_vehicles || []).map((vehicle) => ({
                    value: String(vehicle.id),
                    label: `${vehicle.plate}${vehicle.branch__name ? ` — ${vehicle.branch__name}` : ''}`,
                  })),
                ]}
              />
              {!data?.available_vehicles?.length && <p className="text-xs text-warning">خودروی آزاد و واجد شرایطی برای این دستگاه وجود ندارد.</p>}
              {data?.current_vehicle && (
                <p className="text-[11px] leading-6 text-text-muted">
                  با انتقال، اتصال قبلی در تاریخچه ثبت می‌شود. وضعیت مدیریتی دستگاه، مشتری، شعبه و دریافت اطلاعات GPS تغییر نخواهد کرد.
                </p>
              )}
            </>
          )}
        </div>
      )}
    </Modal>
  );
}

const personalGpsStatus = {
  moving: { label: 'در حال حرکت', variant: 'success', icon: CarFront },
  stopped: { label: 'متوقف', variant: 'info', icon: MapPin },
  offline: { label: 'آفلاین', variant: 'danger', icon: WifiOff },
  unknown: { label: 'وضعیت نامشخص', variant: 'neutral', icon: Wifi },
};

function PersonalDevicesView({ devices, onRefresh }) {
  const [vehicleAssignmentDevice, setVehicleAssignmentDevice] = useState(null);
  const [positions, setPositions] = useState([]);
  const [gpsAvailable, setGpsAvailable] = useState(null);
  const [gpsLoading, setGpsLoading] = useState(true);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [refreshing, setRefreshing] = useState(false);

  const loadPositions = useCallback(async (showLoading = false) => {
    if (showLoading) setRefreshing(true);
    try {
      const result = await devicesAPI.mapPositions();
      setPositions(Array.isArray(result) ? result : []);
      setGpsAvailable(true);
    } catch (err) {
      console.error('Unable to load personal device GPS status:', err);
      setGpsAvailable(false);
    } finally {
      setGpsLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    let timer = null;
    const poll = async () => {
      try {
        const result = await devicesAPI.mapPositions();
        if (!cancelled) {
          setPositions(Array.isArray(result) ? result : []);
          setGpsAvailable(true);
        }
      } catch (err) {
        if (!cancelled) {
          console.error('Unable to refresh personal device GPS status:', err);
          setGpsAvailable(false);
        }
      } finally {
        if (!cancelled) {
          setGpsLoading(false);
          timer = window.setTimeout(poll, 15000);
        }
      }
    };
    poll();
    return () => {
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
    };
  }, []);

  const positionByDevice = useMemo(
    () => new Map(positions.map((item) => [Number(item.device_id), item])),
    [positions],
  );
  const getGpsStatus = useCallback((device) => {
    if (gpsAvailable === false) return 'unknown';
    return positionByDevice.get(Number(device.id))?.status || 'unknown';
  }, [gpsAvailable, positionByDevice]);

  const counts = useMemo(() => {
    const values = devices.map(getGpsStatus);
    return {
      total: devices.length,
      online: values.filter((value) => value === 'moving' || value === 'stopped').length,
      moving: values.filter((value) => value === 'moving').length,
      stopped: values.filter((value) => value === 'stopped').length,
      offline: values.filter((value) => value === 'offline').length,
    };
  }, [devices, getGpsStatus]);

  const filtered = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return devices.filter((device) => {
      const matchesSearch = !needle || [
        device.imei, device.sim_number, device.vehicle_plate,
        device.device_model_manufacturer, device.device_model_name,
        device.subscription_number,
      ].some((value) => String(value || '').toLowerCase().includes(needle));
      if (!matchesSearch) return false;
      if (statusFilter && getGpsStatus(device) !== statusFilter) return false;
      return true;
    });
  }, [devices, search, statusFilter, getGpsStatus]);

  const statusOptions = [
    { value: '', label: 'همه وضعیت‌ها' },
    { value: 'moving', label: 'در حال حرکت' },
    { value: 'stopped', label: 'متوقف' },
    { value: 'offline', label: 'آفلاین' },
    { value: 'unknown', label: 'نامشخص' },
  ];

  return (
    <div className="space-y-5">
      <section className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        <DeviceMetric label="دستگاه‌های من" value={counts.total} icon={Cpu} />
        <DeviceMetric label="متصل به GPS" value={counts.online} icon={Wifi} />
        <DeviceMetric label="در حال حرکت" value={counts.moving} icon={CarFront} />
        <DeviceMetric label="آفلاین" value={counts.offline} icon={WifiOff} />
      </section>

      {gpsAvailable === false && (
        <div className="flex items-start gap-3 rounded-xl border border-warning/30 bg-warning/5 px-4 py-3">
          <WifiOff size={18} className="mt-0.5 shrink-0 text-warning" />
          <div className="min-w-0 flex-1 text-xs leading-6 text-text-secondary">
            در حال حاضر دریافت وضعیت زنده GPS ممکن نیست. فهرست دستگاه‌ها همچنان نمایش داده می‌شود؛ وضعیت اتصال تا برقراری ارتباط مجدد نامشخص است.
          </div>
          <Button size="sm" variant="secondary" icon={RefreshCw} onClick={() => loadPositions(true)} disabled={refreshing}>
            تلاش مجدد
          </Button>
        </div>
      )}

      <Card>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-[minmax(0,1fr)_220px]">
          <Input
            icon={Search}
            placeholder="جستجوی IMEI، سیم‌کارت، مدل، پلاک یا قرارداد..."
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
          <Select
            value={statusFilter}
            onChange={(event) => setStatusFilter(event.target.value)}
            options={statusOptions}
          />
        </div>
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-border-base pt-3 text-[11px] text-text-muted">
          <span>
            نمایش {filtered.length.toLocaleString('fa-IR')} از {devices.length.toLocaleString('fa-IR')} دستگاه
            {gpsLoading ? ' · در حال دریافت وضعیت GPS' : ''}
          </span>
          <div className="flex items-center gap-3">
            <span>متوقف: {counts.stopped.toLocaleString('fa-IR')}</span>
            <button
              type="button"
              onClick={() => { setSearch(''); setStatusFilter(''); }}
              className="text-brand-400 transition-colors hover:text-brand-300 disabled:opacity-40"
              disabled={!search && !statusFilter}
            >
              پاک‌کردن فیلترها
            </button>
            <button
              type="button"
              onClick={() => loadPositions(true)}
              disabled={refreshing}
              className="inline-flex items-center gap-1 text-text-secondary transition-colors hover:text-brand-400 disabled:opacity-50"
            >
              <RefreshCw size={13} className={refreshing ? 'animate-spin' : ''} />
              به‌روزرسانی
            </button>
          </div>
        </div>
      </Card>

      {filtered.length === 0 ? (
        <EmptyState
          icon={Cpu}
          {...getListEmptyState({
            entity: 'دستگاهی',
            hasRecords: devices.length > 0,
            hasFilters: Boolean(search.trim() || statusFilter),
          })}
          action={(search || statusFilter) ? (
            <Button variant="secondary" size="sm" onClick={() => { setSearch(''); setStatusFilter(''); }}>
              پاک کردن جستجو و فیلترها
            </Button>
          ) : null}
        />
      ) : (
        <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
          {filtered.map((device) => {
            const position = positionByDevice.get(Number(device.id));
            const statusKey = getGpsStatus(device);
            const status = personalGpsStatus[statusKey] || personalGpsStatus.unknown;
            const StatusIcon = status.icon;
            return (
              <article key={device.id} className="overflow-hidden rounded-2xl border border-border-base bg-bg-elevated shadow-sm transition-colors hover:border-brand/30">
                <div className="flex items-start justify-between gap-3 border-b border-border-base px-4 py-4">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span data-latin-digits="true" className="font-mono text-sm font-semibold text-text-primary">{device.imei}</span>
                      <Badge variant={status.variant}>
                        <span className="inline-flex items-center gap-1.5">
                          <StatusIcon size={12} />
                          {status.label}
                        </span>
                      </Badge>
                    </div>
                    <div className="mt-2 text-sm font-medium text-text-secondary">{formatDeviceModel(device)}</div>
                    <div className="mt-1 text-[11px] text-text-muted">
                      پروتکل: {getDeviceProtocol(device) ? formatProtocol(getDeviceProtocol(device)) : 'هنوز گزارش نشده'}
                    </div>
                    {device.vehicle_plate && (
                      <div className="mt-1 flex items-center gap-1.5 text-xs text-text-muted">
                        <CarFront size={13} />
                        پلاک <span data-latin-digits="true">{device.vehicle_plate}</span>
                      </div>
                    )}
                  </div>
                  <Button
                    size="sm"
                    variant="secondary"
                    icon={CarFront}
                    onClick={() => setVehicleAssignmentDevice(device)}
                    disabled={device.is_archived || !device.subscription_id}
                  >
                    اختصاص خودرو
                  </Button>
                </div>

                <div className="grid grid-cols-2 gap-x-4 gap-y-4 px-4 py-4 sm:grid-cols-3">
                  <div className="min-w-0">
                    <div className="text-[11px] text-text-muted">شماره سیم‌کارت</div>
                    <div data-latin-digits="true" className="mt-1 truncate font-mono text-xs text-text-primary" dir="ltr">{device.sim_number || '—'}</div>
                  </div>
                  <div className="min-w-0">
                    <div className="text-[11px] text-text-muted">آخرین دریافت GPS</div>
                    <div className="mt-1 flex items-center gap-1 text-xs text-text-primary">
                      <Clock3 size={12} className="shrink-0 text-text-muted" />
                      <span>{position?.last_seen ? formatReceivedAt(position.last_seen) : (gpsAvailable === false ? 'در دسترس نیست' : 'داده‌ای ثبت نشده')}</span>
                    </div>
                  </div>
                  <div className="min-w-0">
                    <div className="text-[11px] text-text-muted">سرعت فعلی</div>
                    <div className="mt-1 text-xs font-semibold tabular-nums text-text-primary">
                      {position && statusKey !== 'unknown' ? Number(position.speed || 0).toLocaleString('fa-IR', { maximumFractionDigits: 1 }) + ' کیلومتر بر ساعت' : '—'}
                    </div>
                  </div>
                  <div className="min-w-0">
                    <div className="text-[11px] text-text-muted">قرارداد</div>
                    <div className="mt-1 truncate font-mono text-xs text-text-primary">{device.subscription_number || '—'}</div>
                  </div>
                  <div className="min-w-0">
                    <div className="text-[11px] text-text-muted">نوع دستگاه در قرارداد</div>
                    <div className="mt-1 text-xs text-text-primary">{device.subscription_device_type_display || '—'}</div>
                  </div>
                  <div className="min-w-0">
                    <div className="text-[11px] text-text-muted">مجوز سرویس</div>
                    <div className="mt-1">
                      <Badge variant={device.data_active ? 'success' : 'neutral'}>
                        {device.data_active ? 'فعال' : 'غیرفعال'}
                      </Badge>
                    </div>
                  </div>
                </div>

                {!device.data_active && device.data_inactive_reason && (
                  <div className="border-t border-border-base bg-bg-base/60 px-4 py-2.5 text-[11px] leading-5 text-text-muted">
                    {device.data_inactive_reason}
                  </div>
                )}
              </article>
            );
          })}
        </div>
      )}
      <DeviceVehicleAssignmentModal
        device={vehicleAssignmentDevice}
        onClose={() => setVehicleAssignmentDevice(null)}
        onSaved={async () => {
          setVehicleAssignmentDevice(null);
          await onRefresh?.();
          await loadPositions(true);
        }}
      />
    </div>
  );
}

function DeviceMetric({ label, value, icon: Icon }) {
  return (
    <div className="flex min-w-0 items-center gap-2.5 rounded-xl border border-border-base bg-bg-elevated px-3 py-2.5 shadow-sm">
      <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-bg-base text-brand-400">
        <Icon size={16} />
      </span>
      <div className="min-w-0">
        <div className="truncate text-[10px] text-text-muted sm:text-[11px]">{label}</div>
        <div className="text-sm font-semibold tabular-nums text-text-primary">{value.toLocaleString('fa-IR')}</div>
      </div>
    </div>
  );
}
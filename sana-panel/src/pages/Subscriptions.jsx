import { useState, useMemo, useCallback } from 'react';
import { Search, Plus, FileText, Eye, RotateCw } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import PageHeader from '../components/PageHeader';
import Card from '../components/Card';
import Badge from '../components/Badge';
import Button from '../components/Button';
import Input from '../components/Input';
import Select from '../components/Select';
import ActionMenu from '../components/ActionMenu';
import LoadingSpinner from '../components/LoadingSpinner';
import ErrorState from '../components/ErrorState';
import EmptyState from '../components/EmptyState';
import { getListEmptyState } from '../utils/listEmptyState';
import { useAuth } from '../context/AuthContext';
import { subscriptionsAPI } from '../api/services/subscriptions';
import { useApi } from '../hooks/useApi';
import { toJalali } from '../utils/dateUtils';
import { fetchAllPages } from '../utils/fetchAllPages';

const statusMap = {
  active:    { label: 'فعال',          variant: 'success' },
  pending:   { label: 'در انتظار شروع', variant: 'info'    },
  suspended: { label: 'تعلیق‌شده',      variant: 'warning' },
  expired:   { label: 'منقضی',         variant: 'muted'   },
  cancelled: { label: 'لغو‌شده',        variant: 'danger'  },
};

export default function Subscriptions() {
  const [search, setSearch] = useState('');
  const [filterStatus, setFilterStatus] = useState('');
  const [filterType, setFilterType] = useState('');
  const navigate = useNavigate();
  const { isSiteAdmin } = useAuth();

  const fetchSubscriptions = useCallback(async () => {
    return fetchAllPages((params) => subscriptionsAPI.list(params));
  }, []);

  const { data: subscriptions, loading, error, refetch } = useApi(fetchSubscriptions, []);

  const filtered = useMemo(() => {
    if (!subscriptions) return [];
    return subscriptions.filter((s) => {
      const normalizedSearch = search.trim().toLocaleLowerCase();
      const contractNumber = String(s.contract_number || '').toLocaleLowerCase();
      const customerName = String(s.customer_name || '').toLocaleLowerCase();
      if (normalizedSearch && !contractNumber.includes(normalizedSearch) && !customerName.includes(normalizedSearch)) return false;
      if (filterStatus && s.status !== filterStatus) return false;
      if (filterType && s.customer_type !== filterType) return false;
      return true;
    });
  }, [subscriptions, search, filterStatus, filterType]);

  const getMenuItems = (sub) => {
    const items = [];

    items.push({
      label: 'مشاهده جزئیات',
      icon: Eye,
      onClick: () => navigate(`/panel/subscriptions/${sub.id}`),
    });

    // اگه لغو نشده، دکمه تمدید رو نشون بده
    if (isSiteAdmin && sub.status !== 'cancelled') {
      items.push({
        label: 'تمدید',
        icon: RotateCw,
        onClick: () => navigate(`/panel/subscriptions/${sub.id}?renew=true`),
      });

    }

    return items;
  };

  if (loading) {
    return (
      <div className="space-y-6">
        <PageHeader title="قراردادها" subtitle="در حال بارگذاری..." />
        <Card><LoadingSpinner /></Card>
      </div>
    );
  }

  if (error) {
    return (
      <div className="space-y-6">
        <PageHeader title="قراردادها" subtitle="خطا در دریافت اطلاعات" />
        <Card><ErrorState error={error} onRetry={refetch} /></Card>
      </div>
    );
  }

  return (
    <div className="space-y-6">

      <PageHeader
        title="قراردادها"
        subtitle={`${filtered.length} قرارداد`}
        actions={
          isSiteAdmin ? (
            <Button icon={Plus} onClick={() => navigate('/panel/subscriptions/new')}>
              قرارداد جدید
            </Button>
          ) : null
        }
      />

      <Card>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <Input
            icon={Search}
            placeholder="جستجوی شماره قرارداد یا مشتری..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <Select
            placeholder="همه وضعیت‌ها"
            value={filterStatus}
            onChange={(e) => setFilterStatus(e.target.value)}
            options={Object.entries(statusMap).map(([value, { label }]) => ({ value, label }))}
          />
          <Select
            placeholder="همه انواع"
            value={filterType}
            onChange={(e) => setFilterType(e.target.value)}
            options={[
              { value: 'organization', label: 'سازمانی' },
              { value: 'personal', label: 'شخصی' },
            ]}
          />
        </div>
      </Card>

      <Card>
        {filtered.length === 0 ? (
          <EmptyState
            icon={FileText}
            {...getListEmptyState({
              entity: 'قراردادی',
              hasRecords: Boolean(subscriptions?.length),
              hasFilters: Boolean(search.trim() || filterStatus || filterType),
            })}
            action={(search.trim() || filterStatus || filterType) ? (
              <Button variant="secondary" size="sm" onClick={() => {
                setSearch('');
                setFilterStatus('');
                setFilterType('');
              }}>
                پاک کردن جستجو و فیلترها
              </Button>
            ) : isSiteAdmin ? (
              <Button icon={Plus} onClick={() => navigate('/panel/subscriptions/new')}>
                ساخت اولین قرارداد
              </Button>
            ) : null}
          />
        ) : (
          <>
          <div className="grid grid-cols-1 gap-3 lg:hidden">
            {filtered.map((s) => {
              const st = statusMap[s.status] || statusMap.expired;
              const daysLeft = s.days_until_expiry;
              return (
                <article key={s.id} className="rounded-card border border-border-base bg-bg-base p-3">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <button onClick={() => navigate(`/panel/subscriptions/${s.id}`)} className="font-mono text-sm font-semibold text-brand-400">{s.contract_number}</button>
                      <div className="mt-1 break-words text-sm text-text-primary">{s.customer_name}</div>
                    </div>
                    <ActionMenu items={getMenuItems(s)} />
                  </div>
                  <div className="mt-3 grid grid-cols-2 gap-x-3 gap-y-3 border-t border-border-base pt-3 text-xs">
                    <div><div className="text-text-muted">نوع مشتری</div><div className="mt-1"><span className={s.customer_type === 'organization' ? 'subscriptions-customer-type-badge' : undefined}><Badge variant={s.customer_type === 'organization' ? 'brand' : 'info'}>{s.customer_type === 'organization' ? 'سازمانی' : 'شخصی'}</Badge></span></div></div>
                    <div><div className="text-text-muted">وضعیت قرارداد</div><div className="mt-1"><Badge variant={st.variant}>{st.label}</Badge></div></div>
                    <div><div className="text-text-muted">شروع</div><div className="mt-1 font-mono text-text-primary">{toJalali(s.start_date)}</div></div>
                    <div><div className="text-text-muted">پایان</div><div className="mt-1 font-mono text-text-primary">{toJalali(s.end_date)}</div></div>
                    <div><div className="text-text-muted">روز مانده</div><div className={`mt-1 font-mono ${daysLeft < 0 ? 'text-danger' : daysLeft <= 30 ? 'text-warning' : 'text-text-primary'}`}>{daysLeft < 0 ? `منقضی (${Math.abs(daysLeft)} روز پیش)` : `${daysLeft} روز`}</div></div>
                    <div><div className="text-text-muted">دستگاه‌های فعال</div><div className="mt-1 font-mono text-text-primary">{s.active_device_count ?? 0}</div></div>
                    <div><div className="text-text-muted">پرداخت‌شده</div><div className="mt-1 font-mono text-text-primary">{Number(s.paid_payment_amount || 0).toLocaleString('fa-IR')} ریال</div></div>
                    <div><div className="text-text-muted">پرداخت آینده</div><div className="mt-1 font-mono text-text-primary">{Number(s.future_payment_amount || 0).toLocaleString('fa-IR')} ریال</div></div>
                  </div>
                </article>
              );
            })}
          </div>
          <div className="hidden w-full min-w-0 overflow-x-auto lg:block">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border-base">
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">شماره قرارداد</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">مشتری</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">نوع</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">شروع</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">پایان</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">روز مانده</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">دستگاه‌های فعال</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">پرداخت‌شده</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">پرداخت آینده</th>
                  <th className="text-right py-3 px-4 text-xs font-medium text-text-muted">وضعیت</th>
                  <th className="w-12"></th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((s) => {
                  const st = statusMap[s.status] || statusMap.expired;
                  const daysLeft = s.days_until_expiry;
                  return (
                    <tr key={s.id} className="border-b border-border-base last:border-0 hover:bg-bg-hover transition-colors">
                      <td className="py-3 px-4">
                        <button
                          onClick={() => navigate(`/panel/subscriptions/${s.id}`)}
                          className="font-mono text-brand-400 hover:text-brand-500 text-xs"
                        >
                          {s.contract_number}
                        </button>
                      </td>
                      <td className="py-3 px-4 text-text-primary">{s.customer_name}</td>
                      <td className="py-3 px-4">
                        <span className={s.customer_type === 'organization' ? 'subscriptions-customer-type-badge' : undefined}>
                          <Badge variant={s.customer_type === 'organization' ? 'brand' : 'info'}>
                            {s.customer_type === 'organization' ? 'سازمانی' : 'شخصی'}
                          </Badge>
                        </span>
                      </td>
                      <td className="py-3 px-4 text-text-secondary font-mono text-xs">{toJalali(s.start_date)}</td>
                      <td className="py-3 px-4 text-text-secondary font-mono text-xs">{toJalali(s.end_date)}</td>
                      <td className="py-3 px-4">
                        <span className={`font-mono text-xs ${daysLeft < 0 ? 'text-danger' : daysLeft <= 30 ? 'text-warning' : 'text-text-secondary'}`}>
                          {daysLeft < 0 ? `منقضی (${Math.abs(daysLeft)} روز پیش)` : `${daysLeft} روز`}
                        </span>
                      </td>
                      <td className="py-3 px-4 text-text-secondary font-mono text-xs">{s.active_device_count ?? 0}</td>
                      <td className="py-3 px-4 text-text-secondary font-mono text-xs">
                        {Number(s.paid_payment_amount || 0).toLocaleString('fa-IR')} ریال
                      </td>
                      <td className="py-3 px-4 text-text-secondary font-mono text-xs">
                        {Number(s.future_payment_amount || 0).toLocaleString('fa-IR')} ریال
                      </td>
                      <td className="py-3 px-4"><Badge variant={st.variant}>{st.label}</Badge></td>
                      <td className="py-3 px-2">
                        <ActionMenu items={getMenuItems(s)} />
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

    </div>
  );
}
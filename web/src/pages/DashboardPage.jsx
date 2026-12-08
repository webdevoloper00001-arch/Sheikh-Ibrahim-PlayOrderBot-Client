import React, { useEffect, useState, useCallback, useRef } from 'react';
import {
  Users,
  ShoppingCart,
  Wallet,
  TrendingUp,
  ArrowUpRight,
  Clock,
  CheckCircle2,
  AlertCircle,
  RefreshCw,
  Activity,
  Layers,
  ShieldCheck,
} from 'lucide-react';
import {
  Chart as ChartJS,
  CategoryScale,
  LinearScale,
  PointElement,
  LineElement,
  Title,
  Tooltip,
  Legend,
  Filler,
} from 'chart.js';
import { Line } from 'react-chartjs-2';

import { Card, CardHeader, CardBody } from '../components/common/Card';
import { Badge } from '../components/common/Badge';
import { Button } from '../components/common/Button';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { AlertBanner } from '../components/common/AlertBanner';
import { ErrorBoundary } from '../components/common/ErrorBoundary';
import { dashboardApi } from '../api/client';

ChartJS.register(
  CategoryScale,
  LinearScale,
  PointElement,
  LineElement,
  Title,
  Tooltip,
  Legend,
  Filler
);

const PERIODS = [
  { key: 'today', label: 'Today' },
  { key: 'yesterday', label: 'Yesterday' },
  { key: '7d', label: 'Last 7 Days' },
  { key: '30d', label: 'Last 30 Days' },
  { key: 'this_month', label: 'This Month' },
];

export function DashboardPage({ onNavigate }) {
  const [period, setPeriod] = useState('today');
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState(null);

  const [overview, setOverview] = useState({
    dau: 0,
    wau: 0,
    total_users: 0,
    active_users: 0,
    pending_orders: 0,
    orders_approved: 0,
    total_orders_approved: 0,
    period_orders_approved: 0,
    orders_rejected: 0,
    total_orders: 0,
    approval_rate: 0,
    total_volume_bdt: 0,
    confirmed_volume_bdt: 0,
    total_withdrawn_bdt: 0,
    pending_payouts_bdt: 0,
    pending_payouts_count: 0,
    total_user_balances_bdt: 0,
    server_status: 'Online',
    queue_status: 'Normal',
    system_status: 'Online',
  });

  const [charts, setCharts] = useState({
    labels: [],
    datasets: {
      order_volume_bdt: [],
      orders_count: [],
      completed_orders_count: [],
      payout_volume_bdt: [],
    },
  });

  const [activities, setActivities] = useState([]);
  const [chartError, setChartError] = useState(null);
  const requestIdRef = useRef(0);
  const abortControllerRef = useRef(null);

  const isTransientError = (resOrErr) => {
    const status = resOrErr?.status ?? resOrErr?.statusCode;
    const msg = String(resOrErr?.message || '');
    return (
      status === 503 ||
      status === 502 ||
      status === 504 ||
      status === 429 ||
      /\b(503|502|504|429)\b/.test(msg) ||
      /network|timeout|temporarily unavailable/i.test(msg)
    );
  };

  const fetchWithTransientRetry = useCallback(async (fn, signal) => {
    const delays = [600, 1200, 2000];
    let lastRes = null;
    for (let attempt = 0; attempt <= delays.length; attempt += 1) {
      if (signal?.aborted) return { ok: false, aborted: true };
      try {
        const res = await fn();
        if (signal?.aborted) return { ok: false, aborted: true };
        if (res && res.ok !== false) return res;
        lastRes = res;
        if (attempt < delays.length && isTransientError(res)) {
          await new Promise((resolve) => setTimeout(resolve, delays[attempt]));
          continue;
        }
        return res;
      } catch (err) {
        if (signal?.aborted || err?.name === 'AbortError') return { ok: false, aborted: true };
        lastRes = { ok: false, message: err?.message || 'Network request failed.' };
        if (attempt < delays.length && isTransientError(err)) {
          await new Promise((resolve) => setTimeout(resolve, delays[attempt]));
          continue;
        }
        return lastRes;
      }
    }
    return lastRes || { ok: false, message: 'Temporary service error.' };
  }, []);

  const loadData = useCallback(async (isRefresh = false) => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
    const controller = new AbortController();
    abortControllerRef.current = controller;
    const reqId = ++requestIdRef.current;

    if (isRefresh) setRefreshing(true);
    else setLoading(true);
    setError(null);
    setChartError(null);

    try {
      const [ovRes, chRes, actRes] = await Promise.all([
        fetchWithTransientRetry(() => dashboardApi.getOverview(period), controller.signal),
        fetchWithTransientRetry(
          () => dashboardApi.getCharts(period === '30d' || period === 'this_month' ? 30 : 7),
          controller.signal
        ),
        fetchWithTransientRetry(() => dashboardApi.getRecentActivity(15), controller.signal),
      ]);

      if (controller.signal.aborted || reqId !== requestIdRef.current) return;

      if (ovRes?.ok && ovRes.overview) {
        setOverview(ovRes.overview);
      } else if (ovRes && !ovRes.ok && !ovRes.aborted) {
        setError(ovRes.message || 'Failed to load dashboard overview.');
      }

      if (chRes?.ok && chRes.charts && typeof chRes.charts === 'object') {
        setChartError(null);
        const rawDatasets = chRes.charts.datasets || {};
        const safeLabels = Array.isArray(chRes.charts.labels) ? chRes.charts.labels : [];
        setCharts({
          period: chRes.charts.period || period,
          labels: safeLabels,
          datasets: {
            order_volume_bdt: Array.isArray(rawDatasets.order_volume_bdt)
              ? rawDatasets.order_volume_bdt
              : [],
            orders_count: Array.isArray(rawDatasets.orders_count)
              ? rawDatasets.orders_count
              : [],
            dau_count: Array.isArray(rawDatasets.dau_count)
              ? rawDatasets.dau_count
              : [],
            disbursements_bdt: Array.isArray(rawDatasets.disbursements_bdt)
              ? rawDatasets.disbursements_bdt
              : [],
            approved_count: Array.isArray(rawDatasets.approved_count)
              ? rawDatasets.approved_count
              : [],
            rejected_count: Array.isArray(rawDatasets.rejected_count)
              ? rawDatasets.rejected_count
              : [],
          },
        });
      } else if (chRes && !chRes.ok && !chRes.aborted) {
        setChartError(chRes.message || 'Unable to load analytics series data.');
      }

      if (actRes?.ok && Array.isArray(actRes.activities)) {
        setActivities(actRes.activities);
      }
    } catch (err) {
      if (controller.signal.aborted || reqId !== requestIdRef.current) return;
      setError(err?.message || 'Unexpected error while loading dashboard metrics.');
    } finally {
      if (reqId === requestIdRef.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, [period, fetchWithTransientRetry]);

  useEffect(() => {
    loadData();
    const onFocusOrVisible = () => {
      if (document.visibilityState === 'visible') {
        loadData(true);
      }
    };
    window.addEventListener('focus', onFocusOrVisible);
    document.addEventListener('visibilitychange', onFocusOrVisible);
    const intervalId = setInterval(() => {
      if (document.visibilityState === 'visible') {
        loadData(true);
      }
    }, 300000);
    return () => {
      window.removeEventListener('focus', onFocusOrVisible);
      document.removeEventListener('visibilitychange', onFocusOrVisible);
      clearInterval(intervalId);
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
      }
    };
  }, [loadData]);

  const chartLabels = Array.isArray(charts?.labels) && charts.labels.length > 0
    ? charts.labels
    : ['No data'];

  const rawVolumeData = charts?.datasets?.order_volume_bdt;
  const chartVolumeData = Array.isArray(rawVolumeData) && rawVolumeData.length === chartLabels.length
    ? rawVolumeData.map((v) => (typeof v === 'number' && !isNaN(v) ? v : 0))
    : chartLabels.map((_, i) => (Array.isArray(rawVolumeData) && typeof rawVolumeData[i] === 'number' ? rawVolumeData[i] : 0));

  const rawOrdersCount = charts?.datasets?.orders_count;
  const chartOrdersData = Array.isArray(rawOrdersCount) && rawOrdersCount.length === chartLabels.length
    ? rawOrdersCount.map((v) => (typeof v === 'number' && !isNaN(v) ? v : 0))
    : chartLabels.map((_, i) => (Array.isArray(rawOrdersCount) && typeof rawOrdersCount[i] === 'number' ? rawOrdersCount[i] : 0));

  const chartConfig = {
    labels: chartLabels,
    datasets: [
      {
        fill: true,
        label: 'Confirmed Volume (BDT)',
        data: chartVolumeData,
        borderColor: '#4f46e5',
        backgroundColor: 'rgba(79, 70, 229, 0.08)',
        tension: 0.35,
        pointBackgroundColor: '#4f46e5',
        pointBorderColor: '#ffffff',
        pointBorderWidth: 2,
        pointRadius: 4,
        pointHoverRadius: 6,
        yAxisID: 'y',
      },
      {
        fill: false,
        label: 'Orders Count',
        data: chartOrdersData,
        borderColor: '#10b981',
        tension: 0.2,
        pointBackgroundColor: '#10b981',
        pointBorderColor: '#ffffff',
        pointBorderWidth: 2,
        pointRadius: 3,
        yAxisID: 'y1',
      },
    ],
  };

  const chartOptions = {
    responsive: true,
    maintainAspectRatio: false,
    plugins: {
      legend: {
        display: true,
        position: 'top',
        labels: { boxWidth: 12, font: { size: 11 } },
      },
      tooltip: {
        backgroundColor: '#0f172a',
        titleFont: { size: 12 },
        bodyFont: { size: 12 },
        padding: 10,
        cornerRadius: 8,
      },
    },
    scales: {
      x: {
        grid: { display: false },
        ticks: { font: { size: 11 }, color: '#94a3b8' },
      },
      y: {
        type: 'linear',
        display: true,
        position: 'left',
        grid: { color: '#f1f5f9' },
        ticks: {
          font: { size: 11 },
          color: '#94a3b8',
          callback: (value) => `৳${Number(value).toLocaleString()}`,
        },
      },
      y1: {
        type: 'linear',
        display: true,
        position: 'right',
        grid: { drawOnChartArea: false },
        ticks: {
          font: { size: 11 },
          color: '#10b981',
          stepSize: 1,
        },
      },
    },
  };

  const statCards = [
    {
      title: 'Confirmed Order Volume',
      value: `৳${(overview.confirmed_volume_bdt || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} BDT`,
      subtext: `Total: ৳${(overview.total_volume_bdt || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} BDT • Disbursed: ৳${(overview.total_withdrawn_bdt || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} BDT`,
      icon: TrendingUp,
      color: 'text-indigo-600',
      bg: 'bg-indigo-50',
    },
    {
      title: 'Approved Verified Orders',
      value: overview.orders_approved || 0,
      subtext: `Total: ${(overview.total_orders_approved || overview.total_approved_orders || overview.orders_approved || 0).toLocaleString()} • 100% verified & credited`,
      icon: ShoppingCart,
      color: 'text-emerald-600',
      bg: 'bg-emerald-50',
      action: () => onNavigate?.('orders'),
    },
    {
      title: 'Pending Withdrawals (FIFO)',
      value: overview.pending_payouts_count || 0,
      subtext: `৳${(overview.pending_payouts_bdt || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} BDT pending`,
      icon: Wallet,
      color: 'text-amber-600',
      bg: 'bg-amber-50',
      action: () => onNavigate?.('withdrawals'),
    },
    {
      title: 'Active Users (DAU / WAU)',
      value: `${overview.dau || 0} DAU`,
      subtext: `${overview.wau || 0} WAU • ${(overview.total_users || 0).toLocaleString()} Total`,
      icon: Users,
      color: 'text-emerald-600',
      bg: 'bg-emerald-50',
      action: () => onNavigate?.('users'),
    },
  ];

  return (
    <div className="space-y-6">
      {/* Top Banner / Welcome & Controls */}
      <div className="bg-gradient-to-r from-brand-700 via-indigo-600 to-indigo-800 rounded-2xl p-6 text-white shadow-elevated relative overflow-hidden">
        <div className="relative z-10 flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div className="max-w-2xl">
            <div className="flex items-center gap-2 mb-3">
              <Badge variant="neutral" size="sm" className="bg-white/20 text-white border-white/20">
                <ShieldCheck className="w-3.5 h-3.5 mr-1" />
                Server: {overview.server_status || 'Online'}
              </Badge>
              <Badge variant="neutral" size="sm" className="bg-white/20 text-white border-white/20">
                <Activity className="w-3.5 h-3.5 mr-1" />
                Queue: {overview.queue_status || 'Normal'}
              </Badge>
              <Badge variant="neutral" size="sm" className="bg-white/10 text-white border-white/10">
                Asia/Dhaka (UTC+6)
              </Badge>
            </div>
            <h2 className="text-xl sm:text-2xl font-bold tracking-tight">
              PlayOrderBot Admin Control Center
            </h2>
            <p className="mt-1 text-indigo-100 text-xs sm:text-sm">
              Live automated order verification, double-entry ledger settlement, and FIFO withdrawal processing.
            </p>
          </div>

          <div className="flex items-center gap-2 self-start md:self-auto">
            <Button
              size="sm"
              variant="outline"
              onClick={() => loadData(true)}
              disabled={refreshing || loading}
              className="bg-white/10 text-white border-white/20 hover:bg-white/20"
            >
              <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${refreshing ? 'animate-spin' : ''}`} />
              {refreshing ? 'Syncing...' : 'Refresh'}
            </Button>
          </div>
        </div>
        <div className="absolute -right-8 -bottom-10 opacity-10 pointer-events-none">
          <TrendingUp className="w-64 h-64 text-white" />
        </div>
      </div>

      {/* Period Selector Tabs */}
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div className="flex gap-1 bg-slate-100 p-1 rounded-xl">
          {PERIODS.map((p) => (
            <button
              key={p.key}
              type="button"
              onClick={() => setPeriod(p.key)}
              className={`px-3 py-1.5 text-xs font-semibold rounded-lg transition-colors ${period === p.key
                  ? 'bg-white text-slate-900 shadow-xs'
                  : 'text-slate-600 hover:text-slate-900'
                }`}
            >
              {p.label}
            </button>
          ))}
        </div>
        <div className="text-xs text-slate-500">
          User Balances in Vault: <span className="font-semibold text-slate-800">৳{(overview.total_user_balances_bdt || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} BDT</span>
        </div>
      </div>

      {error && (
        <AlertBanner
          variant="error"
          title="Data Synchronization Notice"
          message={error}
          onDismiss={() => setError(null)}
        />
      )}

      {/* Metric Stat Cards */}
      {loading ? (
        <div className="py-12 flex justify-center">
          <LoadingSpinner size="lg" text="Loading live metrics from Firestore..." />
        </div>
      ) : (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {statCards.map((card, i) => {
              const Icon = card.icon;
              return (
                <Card
                  key={i}
                  className={`hover:border-slate-300 transition-all ${card.action ? 'cursor-pointer' : ''}`}
                  onClick={card.action}
                >
                  <CardBody className="p-5">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-medium text-slate-500">{card.title}</span>
                      <div className={`p-2 rounded-xl ${card.bg} ${card.color}`}>
                        <Icon className="w-5 h-5" />
                      </div>
                    </div>
                    <div className="mt-3">
                      <div className="text-2xl font-bold text-slate-900 tracking-tight">
                        {card.value}
                      </div>
                      <div className="mt-1 text-xs text-slate-500">
                        {card.subtext}
                      </div>
                    </div>
                  </CardBody>
                </Card>
              );
            })}
          </div>

          {/* Main Grid: Chart + Recent Activity */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            {/* Chart Column (2 cols) */}
            <div className="lg:col-span-2">
              <Card className="h-full flex flex-col">
                <CardHeader
                  title="Daily Volume & Order Velocity"
                  subtitle="Asia/Dhaka calendar day boundary aggregation"
                  action={
                    <Badge variant="primary" size="sm">
                      Live Ledger Data
                    </Badge>
                  }
                />
                <CardBody className="p-5 flex-1 min-h-[300px]">
                  {chartError ? (
                    <div className="h-72 w-full flex flex-col items-center justify-center p-4 text-center">
                      <AlertCircle className="w-8 h-8 text-amber-500 mb-2" />
                      <p className="text-xs font-semibold text-slate-700">Analytics Trend Unavailable</p>
                      <p className="text-[11px] text-slate-400 mt-1 max-w-sm">{chartError}</p>
                    </div>
                  ) : (
                    <ErrorBoundary
                      fallback={(err) => (
                        <div className="h-72 w-full flex flex-col items-center justify-center p-4 text-center">
                          <AlertCircle className="w-8 h-8 text-amber-500 mb-2" />
                          <p className="text-xs font-semibold text-slate-700">Analytics Trend Unavailable</p>
                          <p className="text-[11px] text-slate-400 mt-1 max-w-sm">{err?.message || 'Unable to render volume velocity chart.'}</p>
                        </div>
                      )}
                    >
                      <div className="h-72 w-full">
                        <Line data={chartConfig} options={chartOptions} />
                      </div>
                    </ErrorBoundary>
                  )}
                </CardBody>
              </Card>
            </div>

            {/* Recent Activity Column (1 col) */}
            <div>
              <Card className="h-full flex flex-col">
                <CardHeader
                  title="Recent Activity"
                  subtitle="Latest platform operations"
                  action={
                    <button
                      type="button"
                      onClick={() => onNavigate?.('orders')}
                      className="text-xs font-semibold text-brand-600 hover:text-brand-700"
                    >
                      View Orders
                    </button>
                  }
                />
                <CardBody className="p-4 flex-1 overflow-y-auto max-h-[380px]">
                  <div className="space-y-3">
                    {Array.isArray(activities) && activities.length > 0 ? (
                      activities.map((act) => (
                        <div
                          key={act.id}
                          className="flex items-start gap-3 p-2.5 rounded-lg hover:bg-slate-50 transition-colors border border-transparent hover:border-slate-100"
                        >
                          <div className="p-1.5 rounded-lg bg-slate-100 text-slate-600 shrink-0 mt-0.5">
                            <Clock className="w-3.5 h-3.5" />
                          </div>
                          <div className="flex-1 min-w-0">
                            <p className="text-xs font-medium text-slate-800 leading-snug break-words">
                              {act.title}
                            </p>
                            <p className="text-[10px] text-slate-400 mt-0.5">{act.time || act.timestamp || 'Just now'}</p>
                          </div>
                          <Badge
                            variant={
                              (act.status || '').toUpperCase() === 'APPROVED' || (act.status || '').toUpperCase() === 'PAID'
                                ? 'success'
                                : (act.status || '').toUpperCase() === 'REJECTED'
                                  ? 'danger'
                                  : (act.status || '').toUpperCase() === 'INFO'
                                    ? 'info'
                                    : 'warning'
                            }
                            size="sm"
                            className="capitalize text-[10px] shrink-0"
                          >
                            {act.status}
                          </Badge>
                        </div>
                      ))
                    ) : (
                      <div className="text-center py-8 text-xs text-slate-400">
                        No recent activity recorded.
                      </div>
                    )}
                  </div>
                </CardBody>
              </Card>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

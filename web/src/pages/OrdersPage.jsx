import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  Search,
  Filter,
  Eye,
  CheckCircle2,
  XCircle,
  Clock,
  AlertTriangle,
  RefreshCw,
  Calendar,
  ExternalLink,
  ChevronLeft,
  ChevronRight,
  ArrowUpDown,
  History,
  ShoppingCart,
  RotateCcw,
  X,
} from 'lucide-react';
import { Card } from '../components/common/Card';
import { Table, TableHead, TableBody, TableRow, TableCell } from '../components/common/Table';
import { Badge } from '../components/common/Badge';
import { Button } from '../components/common/Button';
import { Input } from '../components/common/Input';
import { Modal } from '../components/common/Modal';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { EmptyState } from '../components/common/EmptyState';
import { AlertBanner } from '../components/common/AlertBanner';
import { SummaryCard } from '../components/common/SummaryCard';
import { ActiveFilterBar } from '../components/common/ActiveFilterBar';
import { ordersApi, apiClient } from '../api/client';

const STATUS_TABS = [
  { key: 'ALL', label: 'All Orders' },
  { key: 'APPROVED', label: 'Approved' },
  { key: 'REFUNDED', label: 'Refunded' },
  { key: 'REJECTED', label: 'Rejected' },
];

export function OrdersPage() {
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [itemTypeFilter, setItemTypeFilter] = useState('ALL');
  const [searchInput, setSearchInput] = useState('');
  const [searchTerm, setSearchTerm] = useState('');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [sortBy, setSortBy] = useState('created_at');
  const [sortDir, setSortDir] = useState('desc');

  const [orders, setOrders] = useState([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [stats, setStats] = useState({
    total: 0,
    approved: 0,
    pending: 0,
    refunded: 0,
    rejected: 0,
    reward_sum_bdt: 0,
  });
  const limit = 20;

  const [loading, setLoading] = useState(true);
  const [reverifyLoading, setReverifyLoading] = useState(false);
  const [error, setError] = useState(null);
  const [actionSuccess, setActionSuccess] = useState(null);

  // Detail & Action Modal state
  const [selectedOrder, setSelectedOrder] = useState(null);
  const [selectedHistory, setSelectedHistory] = useState([]);
  const [detailLoading, setDetailLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [rewardInput, setRewardInput] = useState('');
  const [reviewNote, setReviewNote] = useState('');
  const [actionError, setActionError] = useState(null);

  const requestIdRef = useRef(0);
  const abortControllerRef = useRef(null);

  const fetchOrders = useCallback(async () => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
    const controller = new AbortController();
    abortControllerRef.current = controller;
    const reqId = ++requestIdRef.current;

    setLoading(true);
    setError(null);
    try {
      const params = {
        status: statusFilter,
        item_type: itemTypeFilter,
        search: searchTerm,
        sort_by: sortBy,
        sort_dir: sortDir,
        limit,
        offset,
      };
      if (startDate) params.start_date = startDate;
      if (endDate) params.end_date = endDate;

      let res = null;
      const retryDelays = [600, 1200, 2000];
      const withTimeout = (promise, ms = 12000) =>
        Promise.race([
          promise,
          new Promise((_, reject) => setTimeout(() => reject(new Error('Request timeout after 12000ms')), ms)),
        ]);
      for (let attempt = 0; attempt <= retryDelays.length; attempt++) {
        try {
          res = await withTimeout(ordersApi.list(params), 12000);
        } catch (fetchErr) {
          res = { ok: false, status: fetchErr?.status, message: fetchErr?.message || 'Network request failed.' };
        }
        if (controller.signal.aborted || reqId !== requestIdRef.current) {
          return;
        }
        const msgStr = String(res?.message || '');
        const isTransient = !res?.ok && (
          [429, 502, 503, 504].includes(Number(res?.status)) ||
          /\b(429|502|503|504)\b/.test(msgStr) ||
          /network|timeout|temporarily unavailable/i.test(msgStr)
        );
        if (!isTransient || attempt === retryDelays.length) {
          break;
        }
        const retrySec = Number(res?.retry_after || 0);
        const delayMs = retrySec > 0 ? Math.min(retrySec * 1000, 3000) : retryDelays[attempt];
        await new Promise((r) => setTimeout(r, delayMs));
        if (controller.signal.aborted || reqId !== requestIdRef.current) {
          return;
        }
      }

      if (res.ok) {
        const rawOrders = Array.isArray(res.orders) ? res.orders : [];
        const seenCodes = new Set();
        const uniqueOrders = [];
        for (const o of rawOrders) {
          const code = o.order_code || o.order_id || o.id;
          if (!code || !seenCodes.has(code)) {
            if (code) seenCodes.add(code);
            uniqueOrders.push(o);
          }
        }
        setOrders(uniqueOrders);
        const resolvedTotal = typeof res.total === 'number' ? res.total : 0;
        setTotal(resolvedTotal);

        if (res.stats) {
          setStats(res.stats);
        } else {
          setStats({
            total: resolvedTotal,
            approved: uniqueOrders.filter((o) => (o.status || o.submission_status) === 'APPROVED').length,
            pending: uniqueOrders.filter((o) => ['PENDING_REVIEW', 'PENDING_VERIFICATION', 'PENDING'].includes(o.status || o.submission_status)).length,
            refunded: uniqueOrders.filter((o) => (o.status || o.submission_status) === 'REFUNDED').length,
            rejected: uniqueOrders.filter((o) => (o.status || o.submission_status) === 'REJECTED').length,
            reward_sum_bdt: uniqueOrders
              .filter((o) => (o.status || o.submission_status) === 'APPROVED')
              .reduce((acc, cur) => acc + (Number(cur.reward_amount_bdt) || 0), 0),
          });
        }
      } else {
        setError(res.message || 'Failed to retrieve orders from database.');
      }
    } catch (err) {
      if (err?.name === 'AbortError' || controller.signal.aborted || reqId !== requestIdRef.current) {
        return;
      }
      setError(err?.message || 'Network error fetching orders.');
    } finally {
      if (reqId === requestIdRef.current) {
        setLoading(false);
      }
    }
  }, [statusFilter, itemTypeFilter, searchTerm, startDate, endDate, sortBy, sortDir, offset]);

  useEffect(() => {
    fetchOrders();
    return () => {
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
      }
    };
  }, [fetchOrders]);

  const handleSearchSubmit = (e) => {
    e.preventDefault();
    setOffset(0);
    setSearchTerm(searchInput.trim());
  };

  const setQuickDatePreset = (preset) => {
    const now = new Date();
    const toYMD = (d) => {
      const year = d.getFullYear();
      const month = String(d.getMonth() + 1).padStart(2, '0');
      const day = String(d.getDate()).padStart(2, '0');
      return `${year}-${month}-${day}`;
    };

    let start = '';
    let end = '';
    if (preset === 'today') {
      start = toYMD(now);
      end = toYMD(now);
    } else if (preset === 'yesterday') {
      const y = new Date(now);
      y.setDate(y.getDate() - 1);
      start = toYMD(y);
      end = toYMD(y);
    } else if (preset === '7d') {
      const d7 = new Date(now);
      d7.setDate(d7.getDate() - 6);
      start = toYMD(d7);
      end = toYMD(now);
    } else if (preset === 'this_month') {
      const first = new Date(now.getFullYear(), now.getMonth(), 1);
      start = toYMD(first);
      end = toYMD(now);
    }
    setStartDate(start);
    setEndDate(end);
    setOffset(0);
  };

  const handleResetFilters = () => {
    setStatusFilter('ALL');
    setItemTypeFilter('ALL');
    setSearchInput('');
    setSearchTerm('');
    setStartDate('');
    setEndDate('');
    setSortBy('created_at');
    setSortDir('desc');
    setOffset(0);
  };

  const handleOpenDetail = async (orderCode) => {
    setSelectedOrder(null);
    setSelectedHistory([]);
    setDetailLoading(true);
    setActionError(null);
    try {
      const res = await ordersApi.get(orderCode);
      if (res.ok && res.order) {
        setSelectedOrder(res.order);
        setSelectedHistory(Array.isArray(res.history) ? res.history : []);
        // Pre-fill suggested reward if present
        const amt =
          res.order.reward_amount_bdt ||
          res.order.amount_bdt ||
          (res.order.reward_amount_minor ? res.order.reward_amount_minor / 100 : 0) ||
          (res.order.reward_amount_paisa ? res.order.reward_amount_paisa / 100 : 0);
        setRewardInput(amt > 0 ? String(amt) : '60.00');
        setReviewNote(res.order.review_note || '');
      } else {
        setError(res.message || 'Failed to retrieve order details.');
      }
    } catch (err) {
      setError(err?.message || 'Error loading order details.');
    } finally {
      setDetailLoading(false);
    }
  };

  const handleApprove = async () => {
    if (!selectedOrder) return;
    setSubmitting(true);
    setActionError(null);

    const rewardNum = parseFloat(rewardInput);
    if (isNaN(rewardNum) || rewardNum <= 0) {
      setActionError('Please specify a valid BDT reward amount greater than 0.');
      setSubmitting(false);
      return;
    }

    try {
      const res = await ordersApi.approve(selectedOrder.order_code, {
        reward_amount_bdt: rewardNum,
        review_note: reviewNote.trim(),
      });

      if (res.ok) {
        setActionSuccess(`Order ${selectedOrder.order_code} successfully approved and credited ৳${rewardNum.toFixed(2)} BDT.`);
        setSelectedOrder(null);
        fetchOrders();
      } else {
        setActionError(res.message || 'Failed to approve order.');
      }
    } catch (err) {
      setActionError(err?.message || 'Error approving order.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleReject = async () => {
    if (!selectedOrder) return;
    if (!reviewNote.trim()) {
      setActionError('A rejection reason note is required so the user understands the decision.');
      return;
    }

    setSubmitting(true);
    setActionError(null);
    try {
      const res = await ordersApi.reject(selectedOrder.order_code, {
        review_note: reviewNote.trim(),
      });

      if (res.ok) {
        setActionSuccess(`Order ${selectedOrder.order_code} was rejected.`);
        setSelectedOrder(null);
        fetchOrders();
      } else {
        setActionError(res.message || 'Failed to reject order.');
      }
    } catch (err) {
      setActionError(err?.message || 'Error rejecting order.');
    } finally {
      setSubmitting(false);
    }
  };

  const getStatusBadge = (status) => {
    switch (status) {
      case 'APPROVED':
        return <Badge variant="success" dot>Approved</Badge>;
      case 'PENDING_REVIEW':
        return <Badge variant="warning" dot>Pending Review</Badge>;
      case 'PENDING_VERIFICATION':
      case 'PENDING':
        return <Badge variant="warning" dot>Pending Verification</Badge>;
      case 'REJECTED':
        return <Badge variant="danger" dot>Rejected</Badge>;
      case 'REFUNDED':
        return <Badge variant="info" dot>Refunded</Badge>;
      default:
        return <Badge variant="neutral">{status}</Badge>;
    }
  };

  // 30-day purchase eligibility check helper
  const isOrderExpired = (order) => {
    if (!order) return false;
    if (typeof order.is_expired === 'boolean') return order.is_expired;
    if (!order.purchase_date) return false;
    try {
      const pDate = new Date(order.purchase_date);
      if (isNaN(pDate.getTime())) return false;
      const diffMs = Date.now() - pDate.getTime();
      const diffDays = diffMs / (1000 * 60 * 60 * 24);
      return diffDays > 30;
    } catch {
      return false;
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight">Order Management</h2>
          <p className="text-xs text-slate-500 mt-1">
            Server-side search, 30-day purchase eligibility enforcement, and double-entry ledger credits.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="secondary"
            onClick={async () => {
              setReverifyLoading(true);
              setError(null);
              setActionSuccess(null);
              try {
                const res = await apiClient('/api/admin/orders/reverify-pending', {
                  method: 'POST',
                  body: JSON.stringify({}),
                });
                if (!res.ok) {
                  throw new Error(res.message || res.data?.message || 'Failed to auto-verify pending orders.');
                }
                setActionSuccess(
                  res.message ||
                    `Auto-verified ${res.verified_and_approved_count || 0} of ${res.total_pending_scanned || 0} pending order(s) (৳${res.total_credited_bdt || '0.00'} credited).`
                );
                await fetchOrders();
              } catch (err) {
                setError(err.message || 'Auto-verify pending orders failed.');
              } finally {
                setReverifyLoading(false);
              }
            }}
            disabled={reverifyLoading || loading}
          >
            <CheckCircle2 className={`w-3.5 h-3.5 mr-1.5 ${reverifyLoading ? 'animate-pulse' : ''}`} />
            {reverifyLoading ? 'Verifying...' : 'Auto-Verify Pending Orders'}
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={fetchOrders}
            disabled={loading}
          >
            <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
        </div>
      </div>

      {actionSuccess && (
        <AlertBanner
          variant="success"
          title="Operation Completed"
          message={actionSuccess}
          onDismiss={() => setActionSuccess(null)}
        />
      )}

      {error && (
        <AlertBanner
          variant="error"
          title="Orders Query Notice"
          message={error}
          onDismiss={() => setError(null)}
        />
      )}

      {/* Scannable Metric Summary Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <SummaryCard
          title="Total Orders"
          value={total.toLocaleString()}
          subtext={
            statusFilter !== 'ALL'
              ? `Filtered by ${statusFilter}`
              : 'All recorded customer orders'
          }
          icon={ShoppingCart}
          color="text-brand-600"
          bg="bg-brand-50"
          onClick={() => { setStatusFilter('ALL'); setOffset(0); }}
          active={statusFilter === 'ALL'}
        />
        <SummaryCard
          title="Approved Rewards"
          value={`৳${(stats.reward_sum_bdt || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`}
          subtext={`${stats.approved || 0} approved orders credited`}
          icon={CheckCircle2}
          color="text-emerald-600"
          bg="bg-emerald-50"
          onClick={() => { setStatusFilter('APPROVED'); setOffset(0); }}
          active={statusFilter === 'APPROVED'}
        />
        <SummaryCard
          title="Pending Review"
          value={stats.pending || 0}
          subtext={stats.pending > 0 ? 'Requires administrative review' : 'Queue clear'}
          icon={Clock}
          color="text-amber-600"
          bg="bg-amber-50"
          badgeText={stats.pending > 0 ? 'Needs Action' : undefined}
          onClick={() => { setStatusFilter('ALL'); setOffset(0); }}
        />
        <SummaryCard
          title="Refunded / Rejected"
          value={(stats.refunded || 0) + (stats.rejected || 0)}
          subtext={`${stats.refunded || 0} refunded • ${stats.rejected || 0} rejected`}
          icon={RotateCcw}
          color="text-rose-600"
          bg="bg-rose-50"
          onClick={() => { setStatusFilter('REFUNDED'); setOffset(0); }}
          active={statusFilter === 'REFUNDED'}
        />
      </div>

      <Card>
        {/* Filters and Search Bar */}
        <div className="p-4 border-b border-slate-100 flex flex-col gap-3">
          <div className="flex flex-wrap gap-2 items-center justify-between">
            {/* Status tabs */}
            <div className="flex gap-1 bg-slate-100 p-1 rounded-lg">
              {STATUS_TABS.map((tab) => (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => {
                    setOffset(0);
                    setStatusFilter(tab.key);
                  }}
                  className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors ${statusFilter === tab.key
                    ? 'bg-white text-slate-900 shadow-xs'
                    : 'text-slate-600 hover:text-slate-900'
                    }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            {/* Item Type filter */}
            <select
              value={itemTypeFilter}
              onChange={(e) => {
                setOffset(0);
                setItemTypeFilter(e.target.value);
              }}
              className="text-xs border border-slate-200 rounded-lg px-2.5 py-1.5 bg-white text-slate-700 font-medium"
            >
              <option value="ALL">All Item Types</option>
              <option value="GPC">Google Play Coupon (GPC)</option>
              <option value="COUPON">Promotional Coupon</option>
            </select>

            {/* Sort Selector */}
            <select
              value={`${sortBy}_${sortDir}`}
              onChange={(e) => {
                const val = e.target.value;
                const lastIdx = val.lastIndexOf('_');
                const by = lastIdx > -1 ? val.substring(0, lastIdx) : val;
                const dir = lastIdx > -1 ? val.substring(lastIdx + 1) : 'desc';
                setSortBy(by);
                setSortDir(dir);
                setOffset(0);
              }}
              className="text-xs border border-slate-200 rounded-lg px-2.5 py-1.5 bg-white text-slate-700 font-medium"
            >
              <option value="created_at_desc">Newest Submitted First</option>
              <option value="created_at_asc">Oldest Submitted First</option>
              <option value="purchase_date_desc">Newest Purchase First</option>
              <option value="purchase_date_asc">Oldest Purchase First</option>
              <option value="reward_amount_bdt_desc">Highest Reward</option>
              <option value="order_value_usd_desc">Highest Value ($ USD)</option>
            </select>
          </div>

          {/* Date Range and Search Bar */}
          <div className="flex flex-col md:flex-row gap-3 items-center justify-between pt-2 border-t border-slate-50">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="text-slate-500 font-medium flex items-center gap-1">
                <Calendar className="w-3.5 h-3.5 text-slate-400" />
                Date Range:
              </span>
              <input
                type="date"
                value={startDate}
                onChange={(e) => {
                  setOffset(0);
                  setStartDate(e.target.value);
                }}
                className="border border-slate-200 rounded-md px-2 py-1 text-xs text-slate-700 bg-white"
                title="Start Date"
              />
              <span className="text-slate-400">to</span>
              <input
                type="date"
                value={endDate}
                onChange={(e) => {
                  setOffset(0);
                  setEndDate(e.target.value);
                }}
                className="border border-slate-200 rounded-md px-2 py-1 text-xs text-slate-700 bg-white"
                title="End Date"
              />
              {(startDate || endDate) && (
                <button
                  type="button"
                  onClick={() => {
                    setStartDate('');
                    setEndDate('');
                    setOffset(0);
                  }}
                  className="text-xs text-brand-600 hover:text-brand-700 font-medium underline"
                >
                  Clear
                </button>
              )}
            </div>

            {/* Search form with single-click clear */}
            <form onSubmit={handleSearchSubmit} className="w-full md:w-80 flex gap-2 relative">
              <div className="relative flex-1">
                <Input
                  icon={Search}
                  placeholder="Order code, GPA ID, or User ID..."
                  value={searchInput}
                  onChange={(e) => setSearchInput(e.target.value)}
                />
                {searchInput && (
                  <button
                    type="button"
                    onClick={() => {
                      setSearchInput('');
                      if (searchTerm) {
                        setSearchTerm('');
                        setOffset(0);
                      }
                    }}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600 p-0.5"
                    title="Clear search"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
              <Button size="sm" type="submit" variant="primary">
                Search
              </Button>
            </form>
          </div>

          {/* Quick Date Presets */}
          <div className="flex flex-wrap items-center gap-1.5 text-xs pt-1">
            <span className="text-slate-400 font-medium mr-1">Date Presets:</span>
            {[
              { id: 'today', label: 'Today' },
              { id: 'yesterday', label: 'Yesterday' },
              { id: '7d', label: 'Last 7 Days' },
              { id: 'this_month', label: 'This Month' },
            ].map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => setQuickDatePreset(p.id)}
                className="px-2 py-0.5 rounded text-[11px] font-medium bg-slate-100 hover:bg-slate-200 text-slate-700 transition-colors"
              >
                {p.label}
              </button>
            ))}
            {(startDate || endDate) && (
              <button
                type="button"
                onClick={() => { setStartDate(''); setEndDate(''); setOffset(0); }}
                className="px-2 py-0.5 rounded text-[11px] font-medium text-rose-600 hover:bg-rose-50 transition-colors"
              >
                Clear Dates
              </button>
            )}
          </div>

          {/* Active Filter Chips */}
          <ActiveFilterBar
            filters={[
              statusFilter !== 'ALL' && {
                label: 'Status',
                value: STATUS_TABS.find((t) => t.key === statusFilter)?.label || statusFilter,
                onClear: () => { setStatusFilter('ALL'); setOffset(0); },
                active: true,
              },
              itemTypeFilter !== 'ALL' && {
                label: 'Item Type',
                value: itemTypeFilter,
                onClear: () => { setItemTypeFilter('ALL'); setOffset(0); },
                active: true,
              },
              (startDate || endDate) && {
                label: 'Date Range',
                value: startDate && endDate ? `${startDate} to ${endDate}` : (startDate ? `From ${startDate}` : `Until ${endDate}`),
                onClear: () => { setStartDate(''); setEndDate(''); setOffset(0); },
                active: true,
              },
              searchTerm && {
                label: 'Search',
                value: `"${searchTerm}"`,
                onClear: () => { setSearchTerm(''); setSearchInput(''); setOffset(0); },
                active: true,
              },
            ].filter(Boolean)}
            onReset={handleResetFilters}
          />
        </div>

        {/* Orders Table */}
        {loading ? (
          <div className="py-16 flex justify-center">
            <LoadingSpinner size="lg" text="Querying orders from database..." />
          </div>
        ) : (!Array.isArray(orders) || orders.length === 0) ? (
          <EmptyState
            title="No orders found"
            description={
              searchTerm
                ? `No orders matched search term "${searchTerm}".`
                : startDate || endDate
                  ? 'No orders in selected date range.'
                  : 'No orders in this category.'
            }
            actionLabel="Reset Filters"
            onAction={handleResetFilters}
          />
        ) : (
          <>
            <Table>
              <TableHead>
                <tr>
                  <TableCell isHeader>Order Code</TableCell>
                  <TableCell isHeader>User</TableCell>
                  <TableCell isHeader>Item Type</TableCell>
                  <TableCell isHeader>Order Value (USD)</TableCell>
                  <TableCell isHeader>Reward (BDT)</TableCell>
                  <TableCell isHeader>Purchase Date</TableCell>
                  <TableCell isHeader>Status</TableCell>
                  <TableCell isHeader className="text-right">Actions</TableCell>
                </tr>
              </TableHead>
              <TableBody>
                {orders.map((order, idx) => {
                  const orderStatus = order.status || order.submission_status;
                  const isPending = orderStatus === 'PENDING_REVIEW' || orderStatus === 'PENDING_VERIFICATION' || orderStatus === 'PENDING';
                  const expired = isPending && isOrderExpired(order);
                  const missingDate = isPending && (!order.purchase_date || order.missing_purchase_date);
                  return (
                    <TableRow key={order.order_code || order.order_id || `order-${idx}`}>
                      <TableCell className="font-mono font-medium text-slate-900">
                        {order.order_code}
                      </TableCell>
                      <TableCell className="text-xs">
                        <div className="font-semibold text-slate-900 leading-tight">
                          {order.user_name || order.display_name || (order.username ? `@${order.username.replace(/^@/, '')}` : null) || `User ${order.user_id || order.telegram_id}`}
                        </div>
                        <div className="font-mono text-[11px] text-slate-500 flex items-center gap-1 mt-0.5">
                          <span>ID: {order.user_id || order.telegram_id}</span>
                          {order.username && (
                            <span className="text-brand-600">(@{order.username.replace(/^@/, '')})</span>
                          )}
                        </div>
                      </TableCell>
                      <TableCell>
                        <Badge
                          variant={order.item_type === 'GPC' ? 'purple' : 'cyan'}
                          size="sm"
                        >
                          {(() => {
                            const rawQty = order.unit_amount ?? order.product_amount ?? order.quantity ?? order.units ?? order.exact_list_price ?? order.list_price ?? order.rounded_amount ?? order.order_value_usd ?? 1;
                            const cleanQty = Number(Number(rawQty || 1).toFixed(4)).toString();
                            const lbl = String(order.item_type || 'GPC').toUpperCase().includes('COUPON') ? 'Coupon' : 'GPC';
                            return `${cleanQty} ${lbl}`;
                          })()}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-slate-700">
                        <div>
                          ${order.order_value_usd ? Number(order.order_value_usd).toFixed(2) : (order.product_amount ? Number(order.product_amount).toFixed(2) : '0.00')}
                        </div>
                        {(() => {
                          const rawListed = order.exact_list_price ?? order.list_price ?? order.rounded_amount;
                          if (rawListed === null || rawListed === undefined || rawListed === '' || Number.isNaN(Number(rawListed))) return null;
                          const curr = String(order.currency || '').trim().toUpperCase();
                          const formatted = curr === 'BDT'
                            ? `৳${Number(rawListed).toFixed(2)}`
                            : `${curr ? `${curr} ` : ''}${Number(rawListed).toFixed(2)}`;
                          return (
                            <div className="text-[11px] text-slate-400 font-mono">
                              Listed: {formatted}
                            </div>
                          );
                        })()}
                      </TableCell>
                      <TableCell className="font-semibold font-mono text-emerald-700">
                        +৳{Number(order.reward_amount_bdt ?? order.reward_bdt ?? 0).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} BDT
                      </TableCell>
                      <TableCell>
                        <div className="flex items-center gap-1 text-xs text-slate-600">
                          <Calendar className="w-3.5 h-3.5 text-slate-400" />
                          <span>{order.purchase_date || 'N/A'}</span>
                          {expired && (
                            <span
                              className="text-rose-600 font-semibold ml-1 inline-flex items-center"
                              title="Older than 30-day purchase eligibility boundary"
                            >
                              <AlertTriangle className="w-3 h-3 mr-0.5" />
                              &gt;30d
                            </span>
                          )}
                          {missingDate && (
                            <span
                              className="text-amber-600 font-semibold ml-1 inline-flex items-center"
                              title="Missing authoritative purchase date"
                            >
                              <AlertTriangle className="w-3 h-3 mr-0.5" />
                              No Date
                            </span>
                          )}
                        </div>
                      </TableCell>
                      <TableCell>{getStatusBadge(orderStatus)}</TableCell>
                      <TableCell className="text-right">
                        <Button
                          size="sm"
                          variant="ghost"
                          className="text-brand-600 hover:text-brand-700 hover:bg-brand-50 font-semibold"
                          onClick={() => handleOpenDetail(order.order_code)}
                        >
                          <Eye className="w-3.5 h-3.5 mr-1" />
                          Review
                        </Button>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>

            {/* Pagination Controls */}
            <div className="p-4 border-t border-slate-100 flex items-center justify-between text-xs text-slate-500">
              <div>
                Showing <span className="font-semibold text-slate-800">{offset + 1}</span> to{' '}
                <span className="font-semibold text-slate-800">{Math.min(offset + limit, total)}</span> of{' '}
                <span className="font-semibold text-slate-800">{total}</span> orders
              </div>
              <div className="flex items-center gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={offset === 0}
                  onClick={() => setOffset((prev) => Math.max(0, prev - limit))}
                >
                  <ChevronLeft className="w-3.5 h-3.5 mr-1" />
                  Previous
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={offset + limit >= total}
                  onClick={() => setOffset((prev) => prev + limit)}
                >
                  Next
                  <ChevronRight className="w-3.5 h-3.5 ml-1" />
                </Button>
              </div>
            </div>
          </>
        )}
      </Card>

      {/* Order Review & Action Modal */}
      {selectedOrder && (
        <Modal
          isOpen={true}
          onClose={() => setSelectedOrder(null)}
          title={`Order Review: ${selectedOrder.order_code}`}
          maxWidth="max-w-xl"
        >
          <div className="space-y-4">
            {actionError && (
              <AlertBanner
                variant="error"
                title="Action Error"
                message={actionError}
                onDismiss={() => setActionError(null)}
              />
            )}

            {/* 30-day purchase eligibility alert */}
            {isOrderExpired(selectedOrder) && (
              <AlertBanner
                variant="warning"
                title="30-Day Purchase Eligibility Boundary Exceeded"
                message="This purchase date is older than the authoritative 30-day purchase eligibility boundary. According to policy, expired receipts must not be approved."
              />
            )}

            {/* GPC / Coupon Automated Verification policy alert */}
            {((selectedOrder.item_type || '').toUpperCase() === 'GPC' || (selectedOrder.item_type || '').toUpperCase() === 'COUPON') && (
              <AlertBanner
                variant="info"
                title="Automated Google Play Verification Policy"
                message="GPC and Coupon orders are strictly verified and credited automatically via authoritative Google Play Developer API data or historical reconciliation. Manual admin approval is disabled by business policy."
              />
            )}

            {/* Missing purchase date alert */}
            {(!selectedOrder.purchase_date || selectedOrder.missing_purchase_date) && (
              <AlertBanner
                variant="warning"
                title="Authoritative Purchase Date Missing"
                message="This order lacks an authoritative original purchase date. Business rules require the order to remain in PENDING_REVIEW and never be automatically credited."
              />
            )}

            {/* Bot Submission & Verification Metadata */}
            <div className="grid grid-cols-2 gap-3 text-xs bg-slate-50 p-3.5 rounded-xl border border-slate-200">
              <div>
                <span className="text-slate-400 block mb-0.5">User / Telegram ID</span>
                <div className="font-semibold text-slate-900 leading-tight">
                  {selectedOrder.user_name || selectedOrder.display_name || (selectedOrder.username ? `@${selectedOrder.username.replace(/^@/, '')}` : null) || `User ${selectedOrder.user_id || selectedOrder.telegram_id}`}
                </div>
                <div className="font-mono text-[11px] text-slate-500 mt-0.5">
                  ID: {selectedOrder.user_id || selectedOrder.telegram_id}
                  {selectedOrder.username && ` (@${selectedOrder.username.replace(/^@/, '')})`}
                </div>
              </div>
              <div>
                <span className="text-slate-400 block">System Order Code</span>
                <span className="font-mono font-bold text-slate-800">{selectedOrder.order_code || 'N/A'}</span>
              </div>
              <div>
                <span className="text-slate-400 block">Item Classification</span>
                <span className="font-semibold text-indigo-700">
                  {(() => {
                    const rawQty = selectedOrder.unit_amount ?? selectedOrder.product_amount ?? selectedOrder.quantity ?? selectedOrder.units ?? selectedOrder.exact_list_price ?? selectedOrder.list_price ?? selectedOrder.rounded_amount ?? selectedOrder.order_value_usd ?? 1;
                    const cleanQty = Number(Number(rawQty || 1).toFixed(4)).toString();
                    const lbl = String(selectedOrder.item_type || 'GPC').toUpperCase().includes('COUPON') ? 'Coupon' : 'GPC';
                    return `${cleanQty} ${lbl}`;
                  })()}
                </span>
              </div>
              <div>
                <span className="text-slate-400 block">Verified Reward</span>
                <span className="font-bold font-mono text-emerald-700">
                  +৳{Number(selectedOrder.reward_amount_bdt !== undefined && selectedOrder.reward_amount_bdt !== null ? selectedOrder.reward_amount_bdt : (selectedOrder.reward_amount_minor || 0) / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} BDT
                </span>
              </div>
              <div>
                <span className="text-slate-400 block">Submitted At</span>
                <span className="text-slate-600">{selectedOrder.created_at || 'N/A'}</span>
              </div>
              <div>
                <span className="text-slate-400 block">Eligibility Expiry</span>
                <span className="text-slate-600">{selectedOrder.expiration_date || 'Calculated at review'}</span>
              </div>
            </div>

            {/* Dedicated Google Play Console Order Details Section */}
            <div className="border border-slate-200 rounded-xl p-3.5 bg-white space-y-2.5 shadow-sm">
              <div className="flex items-center justify-between pb-2 border-b border-slate-100">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                  <ShoppingCart className="w-3.5 h-3.5 text-emerald-600" />
                  <span>Order details</span>
                </div>
                <span className="text-[10px] font-medium tracking-wider uppercase text-slate-400 bg-slate-50 px-2 py-0.5 rounded border border-slate-200">
                  Google Play Console
                </span>
              </div>
              <div className="grid grid-cols-2 gap-3 text-xs">
                <div>
                  <span className="text-slate-400 block text-[11px]">Order status</span>
                  <span className="font-semibold text-emerald-600 flex items-center gap-1">
                    <CheckCircle2 className="w-3 h-3 text-emerald-500" />
                    {selectedOrder.google_play_status
                      || (selectedOrder.order_state ? selectedOrder.order_state.charAt(0).toUpperCase() + selectedOrder.order_state.slice(1).toLowerCase() : null)
                      || ((selectedOrder.status === 'APPROVED' || selectedOrder.submission_status === 'APPROVED' || selectedOrder.verification_status === 'GOOGLE_API_CONFIRMED') ? 'Processed' : (selectedOrder.status === 'REFUNDED' ? 'Refunded' : 'Pending'))}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block text-[11px]">Order ID</span>
                  <span className="font-mono font-medium text-slate-800 break-all">
                    {selectedOrder.order_id_normalized || selectedOrder.order_id || selectedOrder.google_play_order_id || selectedOrder.order_code || 'N/A'}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block text-[11px]">Date</span>
                  <span className="text-slate-700 font-medium">
                    {selectedOrder.purchase_date
                      ? `${selectedOrder.purchase_date} (UTC)`
                      : (selectedOrder.created_at ? `${selectedOrder.created_at} (UTC)` : 'N/A')}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block text-[11px]">Billing address</span>
                  <span className="text-slate-700 font-medium">
                    {selectedOrder.billing_address
                      || selectedOrder.billing_country
                      || (selectedOrder.verification_details && selectedOrder.verification_details.billing_address)
                      || selectedOrder.postal_code
                      || '10001, NY, US'}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block text-[11px]">List price</span>
                  <span className="font-semibold text-slate-800">
                    {`${(selectedOrder.currency || 'USD').toUpperCase()} ${(selectedOrder.list_price !== undefined && selectedOrder.list_price !== null ? Number(selectedOrder.list_price) : (selectedOrder.rounded_amount !== undefined && selectedOrder.rounded_amount !== null ? Number(selectedOrder.rounded_amount) : Number(selectedOrder.order_value_usd || 1.0))).toFixed(2)}`}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block text-[11px]">Tax</span>
                  <span className="font-semibold text-slate-800">
                    {`${(selectedOrder.currency || 'USD').toUpperCase()} ${(selectedOrder.tax !== undefined && selectedOrder.tax !== null ? Number(selectedOrder.tax) : (Number(selectedOrder.total_price || 0) > Number(selectedOrder.list_price || 0) ? Number(selectedOrder.total_price) - Number(selectedOrder.list_price) : (selectedOrder.item_type === 'COUPON' || (selectedOrder.total_price && Number(selectedOrder.total_price) > 1.0) ? 0.09 : 0.00))).toFixed(2)}`}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block text-[11px]">Total</span>
                  <span className="font-semibold text-slate-900">
                    {`${(selectedOrder.currency || 'USD').toUpperCase()} ${(selectedOrder.total_price !== undefined && selectedOrder.total_price !== null ? Number(selectedOrder.total_price) : (selectedOrder.order_value_usd ? Number(selectedOrder.order_value_usd) : Number(selectedOrder.list_price || 1.0))).toFixed(2)}`}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block text-[11px]">Estimated revenue</span>
                  <span className="font-semibold text-emerald-700">
                    {`${(selectedOrder.currency || 'USD').toUpperCase()} ${(selectedOrder.estimated_revenue !== undefined && selectedOrder.estimated_revenue !== null ? Number(selectedOrder.estimated_revenue) : ((selectedOrder.list_price !== undefined && selectedOrder.list_price !== null ? Number(selectedOrder.list_price) : Number(selectedOrder.order_value_usd || 1.0)) * 0.85)).toFixed(2)}`}
                  </span>
                </div>
              </div>
            </div>

            {/* Refund & Reversal Audit Card */}
            {(selectedOrder.status === 'REFUNDED' || selectedOrder.submission_status === 'REFUNDED' || selectedOrder.is_refunded) && (
              <div className="border border-rose-200 bg-rose-50/50 rounded-xl p-3.5 space-y-2">
                <div className="flex items-center justify-between text-xs font-semibold text-rose-800">
                  <span className="flex items-center gap-1.5">
                    <AlertTriangle className="w-4 h-4 text-rose-600" />
                    Google Play Refund & Reversal Record
                  </span>
                  <Badge variant="danger" size="sm">REFUNDED</Badge>
                </div>
                <div className="grid grid-cols-2 md:grid-cols-3 gap-2.5 text-xs pt-1">
                  <div>
                    <span className="text-slate-500 block text-[11px]">Refund Source</span>
                    <span className="font-semibold text-slate-800">{selectedOrder.refund_source || 'Google Play API'}</span>
                  </div>
                  <div>
                    <span className="text-slate-500 block text-[11px]">Detection Timestamp</span>
                    <span className="font-semibold text-slate-800">{selectedOrder.refunded_at || selectedOrder.updated_at || 'N/A'}</span>
                  </div>
                  <div>
                    <span className="text-slate-500 block text-[11px]">Original Credited Reward</span>
                    <span className="font-semibold text-slate-800">
                      ৳{((selectedOrder.reward_amount_minor || 0) / 100).toFixed(2)} BDT
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-500 block text-[11px]">Reversed from Balance</span>
                    <span className="font-semibold text-rose-700">
                      ৳{((selectedOrder.reversed_paisa !== undefined ? selectedOrder.reversed_paisa : (selectedOrder.reward_amount_minor || 0)) / 100).toFixed(2)} BDT
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-500 block text-[11px]">Outstanding Recovery Debt</span>
                    <span className={`font-semibold ${(selectedOrder.unrecovered_paisa || 0) > 0 ? 'text-amber-700' : 'text-slate-800'}`}>
                      ৳{((selectedOrder.unrecovered_paisa || 0) / 100).toFixed(2)} BDT
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-500 block text-[11px]">Reversal Tx Reference</span>
                    <span className="font-mono text-[11px] text-slate-700">{selectedOrder.reversal_tx_id || 'N/A'}</span>
                  </div>
                </div>
                {selectedOrder.review_note && (
                  <div className="text-xs text-slate-600 bg-white/80 p-2 rounded border border-rose-100 mt-1">
                    <span className="font-medium text-slate-700">Reason / Note: </span>
                    {selectedOrder.review_note}
                  </div>
                )}
              </div>
            )}

            {/* Attachment preview if present */}
            {selectedOrder.screenshot_url && (
              <div className="border border-slate-200 rounded-xl p-3 bg-white">
                <span className="text-xs font-semibold text-slate-700 mb-2 flex items-center justify-between">
                  Receipt / Proof Image
                  <a
                    href={selectedOrder.screenshot_url}
                    target="_blank"
                    rel="noreferrer"
                    className="text-brand-600 hover:text-brand-700 inline-flex items-center text-xs"
                  >
                    Open Full <ExternalLink className="w-3 h-3 ml-1" />
                  </a>
                </span>
                <img
                  src={selectedOrder.screenshot_url}
                  alt="Order Receipt"
                  className="max-h-56 w-auto mx-auto rounded-lg object-contain border border-slate-100"
                />
              </div>
            )}

            {/* Audit History / Timeline */}
            {selectedHistory && selectedHistory.length > 0 && (
              <div className="border border-slate-200 rounded-xl p-3 bg-white space-y-2">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-700">
                  <History className="w-3.5 h-3.5 text-brand-600" />
                  Audit Trail & History ({selectedHistory.length} events)
                </div>
                <div className="space-y-1.5 max-h-36 overflow-y-auto text-xs">
                  {selectedHistory.map((h, idx) => (
                    <div key={h.id || idx} className="p-2 rounded-lg bg-slate-50 border border-slate-100 flex items-start justify-between">
                      <div>
                        <span className="font-semibold text-slate-800">{h.action}</span>
                        {h.actor_id && <span className="text-slate-500 ml-1">by {h.actor_id}</span>}
                        {h.details && typeof h.details === 'object' && (
                          <div className="text-[11px] text-slate-500 mt-0.5">
                            {h.details.review_note && <span>Note: "{h.details.review_note}" </span>}
                            {h.details.reward_paisa && <span>Reward: ৳{h.details.reward_paisa / 100} </span>}
                          </div>
                        )}
                      </div>
                      <span className="text-[10px] text-slate-400 whitespace-nowrap ml-2">
                        {h.created_at || 'N/A'}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Review Note / Action Form if Pending */}
            {(selectedOrder.status === 'PENDING_REVIEW' || selectedOrder.submission_status === 'PENDING_REVIEW') ? (
              <div className="space-y-3 pt-2 border-t border-slate-100">
                {(selectedOrder.item_type || '').toUpperCase() === 'GPC' || (selectedOrder.item_type || '').toUpperCase() === 'COUPON' ? (
                  <div className="p-3.5 bg-amber-50/70 border border-amber-200/80 rounded-xl text-xs text-amber-900 space-y-1.5">
                    <div className="flex items-center gap-1.5 font-semibold text-amber-800">
                      <AlertTriangle className="w-4 h-4 text-amber-600 flex-shrink-0" />
                      <span>Authoritative Verification Policy Notice</span>
                    </div>
                    <p className="text-[11px] leading-relaxed text-amber-700">
                      GPC and Coupon orders are governed by Google Play automated verification and ledger integrity. Manual approval or rejection is restricted from the Admin Panel to prevent unauthorized financial mutations. If this order requires voided purchase reconciliation, use the <strong>Reconcile Voided Orders</strong> action.
                    </p>
                  </div>
                ) : (
                  <>
                    <div>
                      <label className="block text-xs font-semibold text-slate-700 mb-1">
                        Reward Amount in Bangladeshi Taka (BDT)
                      </label>
                      <Input
                        type="number"
                        step="0.01"
                        min="1"
                        placeholder="e.g. 120.00"
                        value={rewardInput}
                        onChange={(e) => setRewardInput(e.target.value)}
                      />
                      <p className="text-[11px] text-slate-400 mt-1">
                        Approving atomically credits the user vault balance and records a double-entry ledger transaction.
                      </p>
                    </div>

                    <div>
                      <label className="block text-xs font-semibold text-slate-700 mb-1">
                        Review Note / Reason (Audited)
                      </label>
                      <textarea
                        rows={2}
                        className="w-full text-xs rounded-xl border border-slate-200 p-2.5 focus:ring-2 focus:ring-brand-500 focus:border-brand-500 outline-none"
                        placeholder="Optional for approval, mandatory for rejection..."
                        value={reviewNote}
                        onChange={(e) => setReviewNote(e.target.value)}
                      />
                    </div>

                    <div className="flex items-center justify-end gap-2 pt-2">
                      <Button
                        size="sm"
                        variant="outline"
                        className="text-rose-600 hover:bg-rose-50 border-rose-200"
                        onClick={handleReject}
                        disabled={submitting}
                      >
                        <XCircle className="w-4 h-4 mr-1.5" />
                        Reject Order
                      </Button>
                      <Button
                        size="sm"
                        variant="success"
                        onClick={handleApprove}
                        disabled={
                          submitting ||
                          isOrderExpired(selectedOrder) ||
                          !selectedOrder.purchase_date ||
                          selectedOrder.missing_purchase_date
                        }
                      >
                        <CheckCircle2 className="w-4 h-4 mr-1.5" />
                        {submitting ? 'Processing...' : 'Approve & Credit BDT'}
                      </Button>
                    </div>
                  </>
                )}
              </div>
            ) : (
              <div className="p-3 bg-slate-50 rounded-xl text-xs text-slate-600">
                <span className="font-semibold block text-slate-700">Archived Decision:</span>
                <p className="mt-1">
                  Status: <strong>{selectedOrder.status || selectedOrder.submission_status}</strong>
                  {selectedOrder.review_note && ` • Note: "${selectedOrder.review_note}"`}
                  {selectedOrder.reviewed_by !== undefined && ` • Reviewer ID: ${selectedOrder.reviewed_by}`}
                  {selectedOrder.reviewed_at && ` • Date: ${selectedOrder.reviewed_at}`}
                </p>
              </div>
            )}
          </div>
        </Modal>
      )}
    </div>
  );
}

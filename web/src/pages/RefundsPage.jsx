import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import {
  RotateCcw,
  Search,
  CheckCircle2,
  Clock,
  Plus,
  RefreshCw,
  ShieldAlert,
  ChevronLeft,
  ChevronRight,
  FileText,
  Copy,
  Check,
  Download,
  DollarSign,
} from 'lucide-react';
import { Card, CardBody } from '../components/common/Card';
import { Table, TableHead, TableBody, TableRow, TableCell } from '../components/common/Table';
import { Badge } from '../components/common/Badge';
import { Button } from '../components/common/Button';
import { Input } from '../components/common/Input';
import { Modal } from '../components/common/Modal';
import { AlertBanner } from '../components/common/AlertBanner';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { ActiveFilterBar } from '../components/common/ActiveFilterBar';
import { disputesApi, ordersApi, getCachedUser, resolveApiUrl } from '../api/client';

const STATUS_TABS = [
  { id: 'ALL', label: 'All Refunds' },
  { id: 'REVERSED', label: 'Refunded' },
  { id: 'OPEN', label: 'Pending' },
  { id: 'RESOLVED', label: 'Completed' },
];

export function RefundsPage() {
  const [refunds, setRefunds] = useState([]);
  const [totalCount, setTotalCount] = useState(0);
  const [stats, setStats] = useState({
    total: 0,
    open: 0,
    in_review: 0,
    resolved: 0,
    reversed: 0,
    refunded: 0,
    dismissed: 0,
  });
  const [activeTab, setActiveTab] = useState('ALL');
  const [searchQuery, setSearchQuery] = useState('');
  const [isLoading, setIsLoading] = useState(true);
  const [isReconciling, setIsReconciling] = useState(false);
  const [isSyncing, setIsSyncing] = useState(false);
  const [error, setError] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);

  // Pagination
  const [page, setPage] = useState(1);
  const pageSize = 20;

  // User permissions
  const currentUser = useMemo(() => getCachedUser(), []);
  const canWrite = useMemo(() => {
    const role = (currentUser?.role || '').toLowerCase();
    return role === 'super_admin' || role === 'support_agent' || role === 'support' || role === 'operator' || !role;
  }, [currentUser]);

  // Modals
  const [selectedRefund, setSelectedRefund] = useState(null);
  const [isDetailOpen, setIsDetailOpen] = useState(false);
  const [isProcessModalOpen, setIsProcessModalOpen] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [actionError, setActionError] = useState(null);

  // Process direct refund form
  const [refundOrderCode, setRefundOrderCode] = useState('');
  const [refundReason, setRefundReason] = useState('');

  // Execute reversal for pending record
  const [reversalNote, setReversalNote] = useState('');
  const [copiedField, setCopiedField] = useState(null);
  const [isExportingPdf, setIsExportingPdf] = useState(false);

  const handleExportPdf = async () => {
    try {
      setIsExportingPdf(true);
      setActionError(null);
      const url = resolveApiUrl(`/api/admin/disputes/export-pdf?status=${encodeURIComponent(activeTab || 'ALL')}`);
      const token = localStorage.getItem('playorder_admin_token') || sessionStorage.getItem('playorder_admin_token') || '';
      const res = await fetch(url, {
        headers: {
          'x-admin-token': token,
        },
      });
      if (!res.ok) {
        throw new Error(`Export request returned HTTP ${res.status}`);
      }
      const blob = await res.blob();
      const downloadUrl = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = downloadUrl;
      const dateTag = new Date().toISOString().slice(0, 10);
      a.download = `Refund_History_Report_${dateTag}.pdf`;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(downloadUrl);
      document.body.removeChild(a);
    } catch (err) {
      console.error('Failed to export refund history PDF:', err);
      setActionError('Failed to generate Refund History PDF report. Please try again.');
    } finally {
      setIsExportingPdf(false);
    }
  };

  const handleCopy = (text, fieldName) => {
    if (!text) return;
    try {
      navigator.clipboard?.writeText(String(text));
      setCopiedField(fieldName);
      setTimeout(() => setCopiedField(null), 2000);
    } catch {
      // Fallback ignore
    }
  };

  const requestIdRef = useRef(0);
  const abortControllerRef = useRef(null);

  const fetchRefunds = useCallback(async () => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
    const controller = new AbortController();
    abortControllerRef.current = controller;
    const reqId = ++requestIdRef.current;

    setIsLoading(true);
    setError(null);
    try {
      let res = null;
      const retryDelays = [600, 1200, 2000];
      const withTimeout = (promise, ms = 12000) =>
        Promise.race([
          promise,
          new Promise((_, reject) => setTimeout(() => reject(new Error('Request timeout after 12000ms')), ms)),
        ]);
      for (let attempt = 0; attempt <= retryDelays.length; attempt++) {
        try {
          res = await withTimeout(
            disputesApi.list({
              status: activeTab,
              limit: 100,
              offset: (page - 1) * pageSize,
            }),
            12000
          );
        } catch (fetchErr) {
          res = { ok: false, status: fetchErr?.status, message: fetchErr?.message || 'Network request failed.' };
        }
        if (controller.signal.aborted || reqId !== requestIdRef.current) {
          return;
        }
        const msgStr = String(res?.message || '');
        const isTransient = res && res.ok === false && (
          [429, 502, 503, 504].includes(Number(res?.status)) ||
          /\b(429|502|503|504)\b/.test(msgStr) ||
          /network|timeout|temporarily unavailable/i.test(msgStr)
        );
        if (!isTransient || attempt === retryDelays.length) {
          break;
        }
        await new Promise((r) => setTimeout(r, retryDelays[attempt]));
        if (controller.signal.aborted || reqId !== requestIdRef.current) {
          return;
        }
      }
      if (res && res.disputes) {
        const rawList = Array.isArray(res.disputes) ? res.disputes : [];
        const seenCodes = new Set();
        const uniqueList = [];
        for (const d of rawList) {
          const code = d.dispute_code || d.id;
          if (!code || !seenCodes.has(code)) {
            if (code) seenCodes.add(code);
            uniqueList.push(d);
          }
        }
        setRefunds(uniqueList);
        setTotalCount(res.total || uniqueList.length);
        if (res.stats) {
          setStats(res.stats);
        } else {
          const counts = { total: uniqueList.length, open: 0, in_review: 0, resolved: 0, reversed: 0, refunded: 0, dismissed: 0 };
          uniqueList.forEach((d) => {
            const s = (d.status || 'REFUNDED').toUpperCase();
            if (s === 'OPEN') counts.open += 1;
            else if (s === 'IN_REVIEW' || s === 'UNDER_REVIEW') counts.in_review += 1;
            else if (s === 'RESOLVED' || s === 'UPHELD') counts.resolved += 1;
            else if (s === 'REVERSED' || s === 'REFUNDED') counts.reversed += 1;
            else if (s === 'DISMISSED') counts.dismissed += 1;
          });
          setStats(counts);
        }
      } else {
        setRefunds([]);
        setTotalCount(0);
      }
    } catch (err) {
      console.error('Failed to load refunds:', err);
      setError(err.message || 'Failed to load refund records.');
    } finally {
      setIsLoading(false);
    }
  }, [activeTab, page]);

  useEffect(() => {
    fetchRefunds();
    return () => {
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
      }
    };
  }, [fetchRefunds]);

  const handleTabChange = (tabId) => {
    setActiveTab(tabId);
    setPage(1);
  };

  // Client-side search filtering
  const filteredRefunds = useMemo(() => {
    if (!searchQuery.trim()) return refunds;
    const q = searchQuery.toLowerCase().trim();
    return refunds.filter((r) => {
      const code = String(r.dispute_code || r.id || '').toLowerCase();
      const order = String(r.order_code || '').toLowerCase();
      const orderId = String(r.order_id || '').toLowerCase();
      const user = String(r.user_name || r.display_name || r.user_id || r.telegram_id || r.username || '').toLowerCase();
      const reason = String(r.reason || '').toLowerCase();
      const source = String(r.refund_source || '').toLowerCase();
      return (
        code.includes(q) ||
        order.includes(q) ||
        orderId.includes(q) ||
        user.includes(q) ||
        reason.includes(q) ||
        source.includes(q)
      );
    });
  }, [refunds, searchQuery]);

  // Total reversed BDT computed in integer paisa
  const totalReversedBdt = useMemo(() => {
    const totalPaisa = refunds.reduce((sum, r) => {
      const p = Number(r.reversed_paisa ?? r.reward_paisa ?? r.amount_paisa ?? 0);
      return sum + (Number.isFinite(p) && p > 0 ? p : 0);
    }, 0);
    return (totalPaisa / 100).toFixed(2);
  }, [refunds]);

  const totalPages = Math.max(1, Math.ceil(totalCount / pageSize));

  const handleOpenDetail = (record) => {
    setSelectedRefund(record);
    setReversalNote('');
    setActionError(null);
    setIsDetailOpen(true);
  };

  const handleProcessDirectRefund = async (e) => {
    e.preventDefault();
    if (!refundOrderCode.trim() || !refundReason.trim()) return;
    setIsSubmitting(true);
    setActionError(null);
    try {
      const cleanCode = refundOrderCode.trim().toUpperCase();
      await ordersApi.refund(cleanCode, refundReason.trim());
      setSuccessMsg(`Refund processed successfully for order ${cleanCode}. Balance and ledger updated immediately.`);
      setIsProcessModalOpen(false);
      setRefundOrderCode('');
      setRefundReason('');
      await fetchRefunds();
    } catch (err) {
      setActionError(err.message || 'Failed to process order refund.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleExecuteReversal = async (e) => {
    e.preventDefault();
    if (!selectedRefund || !reversalNote.trim()) return;
    setIsSubmitting(true);
    setActionError(null);
    try {
      const recordCode = selectedRefund.dispute_code || selectedRefund.id;
      await disputesApi.updateStatus(recordCode, {
        status: 'REVERSED',
        refund_order: true,
        reason: reversalNote.trim(),
      });
      setSuccessMsg(`Refund reversal executed for ${recordCode}.`);
      setIsDetailOpen(false);
      await fetchRefunds();
    } catch (err) {
      setActionError(err.message || 'Failed to execute refund reversal.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleSyncRefunds = async () => {
    setIsSyncing(true);
    setError(null);
    setSuccessMsg(null);
    try {
      const token = localStorage.getItem('playorder_admin_token') || sessionStorage.getItem('playorder_admin_token') || '';
      const response = await fetch(resolveApiUrl('/api/admin/refunds/sync'), {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}`, 'x-admin-token': token } : {}),
        },
        body: JSON.stringify({
          status: activeTab || 'ALL',
          limit: 100,
          offset: (page - 1) * pageSize,
        }),
      });
      const res = await response.json();
      if (!response.ok || !res?.success) {
        throw new Error(res?.message || `Refund sync failed (HTTP ${response.status}).`);
      }
      const rawList = Array.isArray(res.refunds) ? res.refunds : (Array.isArray(res.disputes) ? res.disputes : []);
      const seenCodes = new Set();
      const uniqueList = [];
      for (const d of rawList) {
        const code = d.dispute_code || d.id;
        if (!code || !seenCodes.has(code)) {
          if (code) seenCodes.add(code);
          uniqueList.push(d);
        }
      }
      setRefunds(uniqueList);
      setTotalCount(res.total || uniqueList.length);
      if (res.stats) {
        setStats(res.stats);
      }
      const rec = res.reconcile_stats || {};
      const newlyRefunded = (rec.refunded || 0) + (rec.live_refunded || 0);
      setSuccessMsg(
        newlyRefunded > 0
          ? `Refunds synced: ${newlyRefunded} new refund(s) applied, ${res.total ?? uniqueList.length} total record(s).`
          : `Refunds synced successfully (${res.total ?? uniqueList.length} record(s) refreshed).`
      );
    } catch (err) {
      setError(err?.message || 'Failed to sync refunds.');
    } finally {
      setIsSyncing(false);
    }
  };

  const handleReconcileRefunds = async () => {
    setIsReconciling(true);
    setError(null);
    try {
      const res = await ordersApi.reconcileRefunds();
      if (res && res.success) {
        const statsObj = res.stats || {};
        setSuccessMsg(
          `Google Play sync completed: Checked ${statsObj.checked || 0} voided & ${statsObj.live_checked || 0} live orders. Refunded ${statsObj.refunded || 0} order(s).`
        );
        await fetchRefunds();
      } else {
        setError(res?.message || 'Failed to sync Google Play refunds.');
      }
    } catch (err) {
      setError(err?.message || 'Failed to connect to Google Play refund reconciliation service.');
    } finally {
      setIsReconciling(false);
    }
  };

  const getStatusBadgeVariant = (st) => {
    const s = String(st || '').toUpperCase();
    if (s === 'REVERSED' || s === 'REFUNDED') return 'danger';
    if (s === 'OPEN' || s === 'IN_REVIEW' || s === 'UNDER_REVIEW') return 'warning';
    if (s === 'RESOLVED' || s === 'UPHELD') return 'success';
    return 'neutral';
  };

  const formatStatusLabel = (st) => {
    const s = String(st || 'REFUNDED').toUpperCase();
    if (s === 'REVERSED' || s === 'REFUNDED') return 'REFUNDED';
    if (s === 'OPEN' || s === 'IN_REVIEW' || s === 'UNDER_REVIEW') return 'PENDING';
    if (s === 'RESOLVED' || s === 'UPHELD') return 'COMPLETED';
    return s;
  };

  const getTabCount = (tabId) => {
    if (tabId === 'ALL') return stats.total || totalCount;
    if (tabId === 'REVERSED') return (stats.reversed || 0) + (stats.refunded || 0);
    if (tabId === 'OPEN') return (stats.open || 0) + (stats.in_review || 0);
    if (tabId === 'RESOLVED') return stats.resolved || 0;
    return 0;
  };

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            <RotateCcw className="w-5 h-5 text-rose-600" />
            Refunds
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            Monitor Google Play and manual order refunds, inspect balance reversals, and execute direct refunds.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canWrite && (
            <Button
              size="sm"
              variant="outline"
              icon={RefreshCw}
              onClick={handleSyncRefunds}
              disabled={isSyncing || isReconciling || isLoading}
            >
              {isSyncing ? 'Syncing...' : 'Sync Refunds'}
            </Button>
          )}
          {canWrite && (
            <Button
              size="sm"
              variant="outline"
              icon={RotateCcw}
              onClick={handleReconcileRefunds}
              disabled={isReconciling || isSyncing || isLoading}
            >
              {isReconciling ? 'Syncing Refunds...' : 'Sync Google Play Refunds'}
            </Button>
          )}
          <Button
            size="sm"
            variant="outline"
            icon={Download}
            onClick={handleExportPdf}
            disabled={isExportingPdf || isLoading}
          >
            {isExportingPdf ? 'Exporting PDF...' : 'Export PDF'}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            icon={RefreshCw}
            onClick={fetchRefunds}
            disabled={isLoading}
          >
            Refresh
          </Button>
          {canWrite && (
            <Button
              size="sm"
              variant="danger"
              icon={Plus}
              onClick={() => {
                setActionError(null);
                setIsProcessModalOpen(true);
              }}
            >
              Process Refund
            </Button>
          )}
        </div>
      </div>

      {/* Refund Summary Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
        <Card className="border-slate-200">
          <CardBody className="p-3.5 sm:p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-500">Total Refunds</span>
              <FileText className="w-4 h-4 text-slate-400" />
            </div>
            <p className="text-xl sm:text-2xl font-bold text-slate-900 mt-1">
              {stats.total || totalCount}
            </p>
            <span className="text-[11px] text-slate-400">All recorded refund entries</span>
          </CardBody>
        </Card>

        <Card className="border-rose-200 bg-rose-50/20">
          <CardBody className="p-3.5 sm:p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-rose-700">Refunded / Reversed</span>
              <RotateCcw className="w-4 h-4 text-rose-500" />
            </div>
            <p className="text-xl sm:text-2xl font-bold text-rose-900 mt-1">
              {(stats.reversed || 0) + (stats.refunded || 0)}
            </p>
            <span className="text-[11px] text-rose-600">Orders reversed in ledger</span>
          </CardBody>
        </Card>

        <Card className="border-amber-200 bg-amber-50/20">
          <CardBody className="p-3.5 sm:p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-amber-700">Pending Review</span>
              <Clock className="w-4 h-4 text-amber-500" />
            </div>
            <p className="text-xl sm:text-2xl font-bold text-amber-900 mt-1">
              {(stats.open || 0) + (stats.in_review || 0)}
            </p>
            <span className="text-[11px] text-amber-600">Awaiting refund action</span>
          </CardBody>
        </Card>

        <Card className="border-emerald-200 bg-emerald-50/20">
          <CardBody className="p-3.5 sm:p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-emerald-700">Reversed Volume</span>
              <DollarSign className="w-4 h-4 text-emerald-500" />
            </div>
            <p className="text-xl sm:text-2xl font-bold text-emerald-900 mt-1">
              ৳{totalReversedBdt}
            </p>
            <span className="text-[11px] text-emerald-600">Total BDT deducted in view</span>
          </CardBody>
        </Card>
      </div>

      {/* Notifications */}
      {error && (
        <AlertBanner
          variant="error"
          title="Refunds Error"
          message={error}
          onClose={() => setError(null)}
        />
      )}
      {successMsg && (
        <AlertBanner
          variant="success"
          title="Success"
          message={successMsg}
          onClose={() => setSuccessMsg(null)}
        />
      )}

      {/* View-Only Notice */}
      {!canWrite && (
        <div className="bg-slate-50 border border-slate-200 rounded-lg p-3 flex items-center gap-2.5 text-xs text-slate-600">
          <ShieldAlert className="w-4 h-4 text-slate-400 flex-shrink-0" />
          <span>
            <strong>View-Only Access:</strong> You can inspect refund records. Only authorized administrators can execute refunds.
          </span>
        </div>
      )}

      {/* Filter & Search Controls */}
      <Card>
        <CardBody className="p-4 space-y-3">
          {/* Status Tabs */}
          <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-100 pb-3">
            {STATUS_TABS.map((tab) => {
              const count = getTabCount(tab.id);
              const isActive = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  onClick={() => handleTabChange(tab.id)}
                  className={`px-3 py-1.5 rounded-md text-xs font-medium transition-colors flex items-center gap-1.5 ${
                    isActive
                      ? 'bg-slate-900 text-white'
                      : 'text-slate-600 hover:bg-slate-100'
                  }`}
                >
                  <span>{tab.label}</span>
                  <span
                    className={`text-[10px] px-1.5 py-0.2 rounded-full font-semibold ${
                      isActive ? 'bg-slate-700 text-white' : 'bg-slate-200 text-slate-600'
                    }`}
                  >
                    {count}
                  </span>
                </button>
              );
            })}
          </div>

          {/* Search Bar */}
          <div className="flex items-center gap-3">
            <div className="relative flex-1">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                placeholder="Search refunds by Refund ID, Order Code, GPA ID, User, or Reason..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="w-full pl-9 pr-8 py-1.5 text-xs rounded-md border border-slate-200 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500"
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={() => setSearchQuery('')}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600 p-0.5"
                  title="Clear search"
                >
                  ✕
                </button>
              )}
            </div>
            <span className="text-xs text-slate-400 font-medium whitespace-nowrap">
              {filteredRefunds.length} {filteredRefunds.length === 1 ? 'refund' : 'refunds'}
            </span>
          </div>

          {/* Active Filter Chips */}
          <ActiveFilterBar
            filters={[
              activeTab !== 'ALL' && {
                label: 'Status',
                value: STATUS_TABS.find((t) => t.id === activeTab)?.label || activeTab,
                onClear: () => handleTabChange('ALL'),
                active: true,
              },
              searchQuery && {
                label: 'Search',
                value: `"${searchQuery}"`,
                onClear: () => setSearchQuery(''),
                active: true,
              },
            ].filter(Boolean)}
            onReset={() => {
              handleTabChange('ALL');
              setSearchQuery('');
            }}
          />
        </CardBody>
      </Card>

      {/* Refunds Table */}
      <Card>
        {isLoading ? (
          <div className="flex items-center justify-center p-12">
            <LoadingSpinner size="lg" />
          </div>
        ) : filteredRefunds.length === 0 ? (
          <div className="p-12 text-center text-slate-500">
            <CheckCircle2 className="w-10 h-10 text-emerald-300 mx-auto mb-3" />
            <p className="text-sm font-medium text-slate-700">No Refund Records Found</p>
            <p className="text-xs text-slate-500 mt-1">
              {activeTab !== 'ALL'
                ? `No refund records match the '${STATUS_TABS.find((t) => t.id === activeTab)?.label || activeTab}' filter.`
                : 'No refunded orders have been recorded yet.'}
            </p>
          </div>
        ) : (
          <>
            <Table>
              <TableHead>
                <tr>
                  <TableCell isHeader>Refund ID</TableCell>
                  <TableCell isHeader>Order Code</TableCell>
                  <TableCell isHeader>User</TableCell>
                  <TableCell isHeader>Source & Reason</TableCell>
                  <TableCell isHeader className="text-right">Amount (BDT)</TableCell>
                  <TableCell isHeader>Status</TableCell>
                  <TableCell isHeader>Date</TableCell>
                  <TableCell isHeader className="text-right">Actions</TableCell>
                </tr>
              </TableHead>
              <TableBody>
                {filteredRefunds.map((r, idx) => {
                  const code = r.dispute_code || r.id || `REF-${idx}`;
                  const orderCode = r.order_code || r.order_id || 'N/A';
                  const gpaId = r.order_id && r.order_id !== orderCode ? r.order_id : null;
                  const uid = r.user_id || r.telegram_id || 'N/A';
                  const displayName = r.user_name || r.display_name;
                  const username = r.username ? String(r.username).replace(/^@/, '') : null;
                  const createdStr = r.created_at ? r.created_at.slice(0, 16) : 'N/A';
                  const amountPaisa = r.reversed_paisa ?? r.amount_paisa ?? r.reward_paisa ?? 0;
                  const amountBdt = typeof r.amount_bdt === 'number' ? r.amount_bdt : (amountPaisa / 100);
                  const sourceLabel = r.refund_source || 'ORDER_REFUND';

                  return (
                    <TableRow key={code || `ref-${idx}`} className="hover:bg-slate-50/50">
                      <TableCell className="font-mono text-xs font-semibold text-slate-900">
                        <div className="flex items-center gap-1.5">
                          <RotateCcw className="w-3.5 h-3.5 text-rose-500 shrink-0" />
                          <span>{code}</span>
                        </div>
                      </TableCell>
                      <TableCell className="font-mono text-xs text-indigo-600 font-medium">
                        <div>
                          <span>{orderCode}</span>
                          {gpaId && (
                            <span className="block text-[10px] text-slate-400 font-mono truncate max-w-[130px]" title={gpaId}>
                              {gpaId}
                            </span>
                          )}
                        </div>
                      </TableCell>
                      <TableCell className="text-xs text-slate-800">
                        <div className="font-semibold text-slate-900 leading-tight">
                          {displayName || (username ? `@${username}` : (uid !== 'N/A' ? `User ${uid}` : 'User'))}
                        </div>
                        <div className="font-mono text-[11px] text-slate-500 flex items-center gap-1 mt-0.5">
                          <span>ID: {uid}</span>
                          {username && (
                            <span className="text-brand-600">(@{username})</span>
                          )}
                        </div>
                      </TableCell>
                      <TableCell className="text-xs text-slate-700 max-w-xs truncate">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span className="inline-block font-semibold px-1.5 py-0.5 rounded text-[10px] bg-rose-100 text-rose-800">
                            {sourceLabel}
                          </span>
                        </div>
                        <span className="text-slate-500 truncate block mt-0.5" title={r.reason}>
                          {r.reason || 'Order refund reversal'}
                        </span>
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs font-bold">
                        {amountPaisa > 0 ? (
                          <span className="text-rose-600">
                            ৳{amountBdt.toFixed(2)}
                          </span>
                        ) : (
                          <span className="text-slate-400 font-normal">—</span>
                        )}
                      </TableCell>
                      <TableCell>
                        <Badge variant={getStatusBadgeVariant(r.status)} dot>
                          {formatStatusLabel(r.status)}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-xs text-slate-500 whitespace-nowrap">
                        {createdStr}
                      </TableCell>
                      <TableCell className="text-right">
                        <Button
                          size="xs"
                          variant="ghost"
                          className="text-brand-600 hover:text-brand-700 hover:bg-brand-50 font-semibold"
                          onClick={() => handleOpenDetail(r)}
                        >
                          Inspect
                        </Button>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>

            {/* Pagination Controls */}
            {totalPages > 1 && (
              <div className="px-4 py-3 border-t border-slate-100 flex items-center justify-between text-xs text-slate-500">
                <span>
                  Showing page {page} of {totalPages} ({totalCount} total refunds)
                </span>
                <div className="flex items-center gap-1">
                  <Button
                    size="xs"
                    variant="ghost"
                    icon={ChevronLeft}
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                    disabled={page === 1}
                  >
                    Previous
                  </Button>
                  <Button
                    size="xs"
                    variant="ghost"
                    icon={ChevronRight}
                    onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                    disabled={page === totalPages}
                  >
                    Next
                  </Button>
                </div>
              </div>
            )}
          </>
        )}
      </Card>

      {/* Refund Detail Modal */}
      <Modal
        isOpen={isDetailOpen}
        onClose={() => setIsDetailOpen(false)}
        title={`Refund Record: ${selectedRefund?.dispute_code || selectedRefund?.id || ''}`}
        maxWidth="max-w-xl"
      >
        {selectedRefund && (
          <div className="space-y-4">
            {actionError && (
              <AlertBanner
                variant="error"
                title="Action Error"
                message={actionError}
                onClose={() => setActionError(null)}
              />
            )}

            <div className="bg-slate-50 p-3.5 rounded-lg border border-slate-100 text-xs space-y-2">
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <span className="text-slate-400 block text-[10px] uppercase font-medium">Target Order</span>
                  <div className="flex items-center gap-1.5 mt-0.5">
                    <strong className="text-slate-900 font-mono text-sm">{selectedRefund.order_code || 'N/A'}</strong>
                    {selectedRefund.order_code && (
                      <button
                        type="button"
                        onClick={() => handleCopy(selectedRefund.order_code, 'order')}
                        className="text-slate-400 hover:text-slate-600 p-0.5 rounded"
                        title="Copy order code"
                      >
                        {copiedField === 'order' ? <Check className="w-3.5 h-3.5 text-emerald-600" /> : <Copy className="w-3.5 h-3.5" />}
                      </button>
                    )}
                  </div>
                  {selectedRefund.order_id && selectedRefund.order_id !== selectedRefund.order_code && (
                    <div className="flex items-center gap-1 text-[11px] text-slate-500 font-mono mt-0.5">
                      <span className="truncate max-w-[180px]">GPA: {selectedRefund.order_id}</span>
                      <button
                        type="button"
                        onClick={() => handleCopy(selectedRefund.order_id, 'gpa')}
                        className="text-slate-400 hover:text-slate-600 p-0.5 rounded"
                        title="Copy GPA Order ID"
                      >
                        {copiedField === 'gpa' ? <Check className="w-3.5 h-3.5 text-emerald-600" /> : <Copy className="w-3.5 h-3.5" />}
                      </button>
                    </div>
                  )}
                </div>
                <div>
                  <span className="text-slate-400 block text-[10px] uppercase font-medium">User Profile</span>
                  <div className="font-semibold text-slate-900 text-xs mt-0.5">
                    {selectedRefund.user_name || selectedRefund.display_name || (selectedRefund.username ? `@${String(selectedRefund.username).replace(/^@/, '')}` : `User ${selectedRefund.user_id || selectedRefund.telegram_id || 'N/A'}`)}
                    {selectedRefund.username && (selectedRefund.user_name || selectedRefund.display_name) && (
                      <span className="text-brand-600 font-normal ml-1">(@{String(selectedRefund.username).replace(/^@/, '')})</span>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5 mt-0.5">
                    <span className="text-slate-500 font-mono text-xs">ID: {selectedRefund.user_id || selectedRefund.telegram_id || 'N/A'}</span>
                    {(selectedRefund.user_id || selectedRefund.telegram_id) && (
                      <button
                        type="button"
                        onClick={() => handleCopy(selectedRefund.user_id || selectedRefund.telegram_id, 'user')}
                        className="text-slate-400 hover:text-slate-600 p-0.5 rounded"
                        title="Copy user ID"
                      >
                        {copiedField === 'user' ? <Check className="w-3.5 h-3.5 text-emerald-600" /> : <Copy className="w-3.5 h-3.5" />}
                      </button>
                    )}
                  </div>
                </div>
              </div>

              <div className="pt-2 border-t border-slate-200/60 grid grid-cols-2 gap-2">
                <div>
                  <span className="text-slate-400 block text-[10px] uppercase font-medium">Refund Amount (BDT)</span>
                  <strong className="text-rose-600 font-mono text-sm">
                    ৳{(((selectedRefund.reversed_paisa ?? selectedRefund.reward_paisa ?? selectedRefund.amount_paisa ?? 0) / 100)).toFixed(2)} BDT
                  </strong>
                  {(selectedRefund.reversed_paisa != null || selectedRefund.reward_paisa != null) && (
                    <span className="block text-[10px] text-slate-400 font-mono">
                      {selectedRefund.reversed_paisa ?? selectedRefund.reward_paisa} paisa
                    </span>
                  )}
                  {selectedRefund.unrecovered_paisa > 0 && (
                    <span className="block text-[10px] text-amber-600 font-medium mt-0.5">
                      Unrecovered Liability: ৳{(selectedRefund.unrecovered_paisa / 100).toFixed(2)}
                    </span>
                  )}
                </div>
                <div>
                  <span className="text-slate-400 block text-[10px] uppercase font-medium">Refund Source</span>
                  <span className="text-slate-800 font-mono text-xs block mt-0.5">
                    {selectedRefund.refund_source || 'MANUAL_ADMIN'}
                  </span>
                </div>
              </div>

              <div className="pt-2 border-t border-slate-200/60 grid grid-cols-2 gap-2">
                <div>
                  <span className="text-slate-400 block text-[10px] uppercase font-medium">Recorded By</span>
                  <span className="text-slate-700">{selectedRefund.opened_by_admin || selectedRefund.opened_by || 'System'}</span>
                </div>
                <div>
                  <span className="text-slate-400 block text-[10px] uppercase font-medium">Status</span>
                  <Badge variant={getStatusBadgeVariant(selectedRefund.status)} dot>
                    {formatStatusLabel(selectedRefund.status)}
                  </Badge>
                </div>
              </div>

              <div className="pt-2 border-t border-slate-200/60">
                <span className="text-slate-400 block text-[10px] uppercase font-medium">Refund Reason / Notes</span>
                <p className="text-slate-800 whitespace-pre-wrap mt-0.5 font-sans">
                  {selectedRefund.reason || selectedRefund.notes || 'No refund description provided.'}
                </p>
              </div>

              {selectedRefund.resolution_reason && (
                <div className="pt-2 border-t border-slate-200/60 bg-emerald-50/50 p-2 rounded">
                  <span className="text-emerald-700 block text-[10px] uppercase font-medium">Completion Notes</span>
                  <p className="text-emerald-900 whitespace-pre-wrap mt-0.5">{selectedRefund.resolution_reason}</p>
                </div>
              )}
            </div>

            {/* Direct Reversal Action (Only for non-finalized pending records) */}
            {canWrite && !selectedRefund.is_order_refund && !['REVERSED', 'REFUNDED', 'RESOLVED', 'DISMISSED'].includes((selectedRefund.status || '').toUpperCase()) ? (
              <form onSubmit={handleExecuteReversal} className="space-y-3 pt-2 border-t border-slate-100">
                <h4 className="text-xs font-semibold text-rose-800 uppercase tracking-wide">
                  Execute Order Refund & Reversal
                </h4>
                <p className="text-[11px] text-slate-600">
                  Atomically reverses the credited reward from the user balance in integer paisa and marks the order as REFUNDED.
                </p>
                <div>
                  <label htmlFor="refund-reversal-note" className="block text-xs font-medium text-slate-700 mb-1">
                    Refund Note (Min 3 characters)
                  </label>
                  <textarea
                    id="refund-reversal-note"
                    rows={2}
                    value={reversalNote}
                    onChange={(e) => setReversalNote(e.target.value)}
                    placeholder="Enter refund justification..."
                    className="block w-full rounded-lg border border-slate-300 text-xs p-2.5 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500 disabled:bg-slate-50"
                    required
                    disabled={isSubmitting}
                  />
                </div>
                <div className="flex items-center justify-end gap-2 pt-2">
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() => setIsDetailOpen(false)}
                    disabled={isSubmitting}
                  >
                    Close
                  </Button>
                  <Button type="submit" variant="danger" disabled={isSubmitting}>
                    {isSubmitting ? 'Processing...' : 'Execute Refund Reversal'}
                  </Button>
                </div>
              </form>
            ) : (
              <div className="flex justify-end pt-2">
                <Button variant="ghost" onClick={() => setIsDetailOpen(false)}>
                  Close
                </Button>
              </div>
            )}
          </div>
        )}
      </Modal>

      {/* Process Direct Refund Modal */}
      <Modal
        isOpen={isProcessModalOpen}
        onClose={() => setIsProcessModalOpen(false)}
        title="Process Order Refund"
        maxWidth="max-w-md"
      >
        <form onSubmit={handleProcessDirectRefund} className="space-y-4">
          {actionError && (
            <AlertBanner
              variant="error"
              title="Refund Error"
              message={actionError}
              onClose={() => setActionError(null)}
            />
          )}

          <Input
            label="Order Code"
            id="refund-order-code"
            value={refundOrderCode}
            onChange={(e) => setRefundOrderCode(e.target.value)}
            placeholder="e.g. ORD-2026-XXXX"
            helperText="Order code to mark as REFUNDED and reverse credited balance."
            required
            disabled={isSubmitting}
          />

          <div>
            <label htmlFor="refund-reason-input" className="block text-xs font-medium text-slate-700 mb-1">
              Refund Reason
            </label>
            <textarea
              id="refund-reason-input"
              rows={3}
              value={refundReason}
              onChange={(e) => setRefundReason(e.target.value)}
              placeholder="e.g. Google Play refund confirmed / reversed order reward..."
              className="block w-full rounded-lg border border-slate-300 text-sm p-3 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500 disabled:bg-slate-50"
              required
              disabled={isSubmitting}
            />
          </div>

          <div className="flex items-center justify-end gap-2 pt-3 border-t border-slate-100">
            <Button
              type="button"
              variant="ghost"
              onClick={() => setIsProcessModalOpen(false)}
              disabled={isSubmitting}
            >
              Cancel
            </Button>
            <Button type="submit" variant="danger" disabled={isSubmitting}>
              {isSubmitting ? 'Processing...' : 'Confirm Refund'}
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  );
}

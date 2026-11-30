import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  RotateCcw,
  AlertCircle,
  Search,
  CheckCircle2,
  Clock,
  Plus,
  RefreshCw,
  ShieldAlert,
  User,
  ChevronLeft,
  ChevronRight,
  HelpCircle,
  ShieldCheck,
  FileText,
  Copy,
  Check,
  Download,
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
import { disputesApi, ordersApi, getCachedUser } from '../api/client';

const STATUS_TABS = [
  { id: 'OPEN', label: 'Open' },
  { id: 'IN_REVIEW', label: 'In Review' },
  { id: 'RESOLVED', label: 'Resolved' },
  { id: 'REVERSED', label: 'Refunded / Reversed' },
  { id: 'DISMISSED', label: 'Dismissed' },
  { id: 'ALL', label: 'All Cases' },
];

export function RefundsPage() {
  const [disputes, setDisputes] = useState([]);
  const [totalCount, setTotalCount] = useState(0);
  const [stats, setStats] = useState({
    total: 0,
    open: 0,
    in_review: 0,
    resolved: 0,
    reversed: 0,
    dismissed: 0,
  });
  const [activeTab, setActiveTab] = useState('OPEN');
  const [searchQuery, setSearchQuery] = useState('');
  const [isLoading, setIsLoading] = useState(true);
  const [isReconciling, setIsReconciling] = useState(false);
  const [error, setError] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);

  // Pagination
  const [page, setPage] = useState(1);
  const pageSize = 20;

  // User permissions
  const currentUser = useMemo(() => getCachedUser(), []);
  const canWrite = useMemo(() => {
    const role = (currentUser?.role || '').toLowerCase();
    return role === 'super_admin' || role === 'support_agent' || role === 'support' || role === 'operator';
  }, [currentUser]);

  // Modals
  const [selectedDispute, setSelectedDispute] = useState(null);
  const [isDetailOpen, setIsDetailOpen] = useState(false);
  const [isNewModalOpen, setIsNewModalOpen] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [actionError, setActionError] = useState(null);

  // New dispute form
  const [newOrderCode, setNewOrderCode] = useState('');
  const [newReason, setNewReason] = useState('');
  const [newCategory, setNewCategory] = useState('ORDER_DISPUTE');

  // Status transition form
  const [targetStatus, setTargetStatus] = useState('RESOLVED');
  const [resolutionReason, setResolutionReason] = useState('');
  const [executeRefund, setExecuteRefund] = useState(false);
  const [copiedField, setCopiedField] = useState(null);
  const [isExportingPdf, setIsExportingPdf] = useState(false);

  const handleExportPdf = async () => {
    try {
      setIsExportingPdf(true);
      setActionError(null);
      const url = `/api/admin/disputes/export-pdf?status=${encodeURIComponent(activeTab || 'ALL')}`;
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

  const fetchDisputes = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const res = await disputesApi.list({
        status: activeTab,
        limit: 100,
        offset: (page - 1) * pageSize,
      });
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
        setDisputes(uniqueList);
        setTotalCount(res.total || uniqueList.length);
        if (res.stats) {
          setStats(res.stats);
        } else {
          // Compute stats fallback from loaded disputes
          const counts = { total: uniqueList.length, open: 0, in_review: 0, resolved: 0, reversed: 0, dismissed: 0 };
          uniqueList.forEach((d) => {
            const s = (d.status || 'OPEN').toUpperCase();
            if (s === 'OPEN') counts.open += 1;
            else if (s === 'IN_REVIEW' || s === 'UNDER_REVIEW') counts.in_review += 1;
            else if (s === 'RESOLVED' || s === 'UPHELD') counts.resolved += 1;
            else if (s === 'REVERSED') counts.reversed += 1;
            else if (s === 'DISMISSED') counts.dismissed += 1;
          });
          setStats(counts);
        }
      } else {
        setDisputes([]);
        setTotalCount(0);
      }
    } catch (err) {
      console.error('Failed to load disputes:', err);
      setError(err.message || 'Failed to load disputes.');
    } finally {
      setIsLoading(false);
    }
  }, [activeTab, page]);

  useEffect(() => {
    fetchDisputes();
  }, [fetchDisputes]);

  // Reset page when tab changes
  const handleTabChange = (tabId) => {
    setActiveTab(tabId);
    setPage(1);
  };

  // Client-side search filtering
  const filteredDisputes = useMemo(() => {
    if (!searchQuery.trim()) return disputes;
    const q = searchQuery.toLowerCase().trim();
    return disputes.filter((d) => {
      const code = String(d.dispute_code || d.id || '').toLowerCase();
      const order = String(d.order_code || '').toLowerCase();
      const orderId = String(d.order_id || '').toLowerCase();
      const user = String(d.user_id || d.telegram_id || d.username || '').toLowerCase();
      const reason = String(d.reason || '').toLowerCase();
      const cat = String(d.category || '').toLowerCase();
      const source = String(d.refund_source || '').toLowerCase();
      return (
        code.includes(q) ||
        order.includes(q) ||
        orderId.includes(q) ||
        user.includes(q) ||
        reason.includes(q) ||
        cat.includes(q) ||
        source.includes(q)
      );
    });
  }, [disputes, searchQuery]);

  const totalPages = Math.max(1, Math.ceil(totalCount / pageSize));

  const handleOpenDetail = (dispute) => {
    setSelectedDispute(dispute);
    const cur = (dispute.status || 'OPEN').toUpperCase();
    setTargetStatus(cur === 'OPEN' ? 'RESOLVED' : cur === 'IN_REVIEW' || cur === 'UNDER_REVIEW' ? 'RESOLVED' : 'IN_REVIEW');
    setResolutionReason('');
    setExecuteRefund(false);
    setActionError(null);
    setIsDetailOpen(true);
  };

  const handleCreateDispute = async (e) => {
    e.preventDefault();
    if (!newOrderCode.trim() || !newReason.trim()) return;
    setIsSubmitting(true);
    setActionError(null);
    try {
      await disputesApi.create({
        order_code: newOrderCode.trim().toUpperCase(),
        reason: newReason.trim(),
        category: newCategory,
      });
      setSuccessMsg(`Dispute created successfully for order ${newOrderCode.trim().toUpperCase()}.`);
      setIsNewModalOpen(false);
      setNewOrderCode('');
      setNewReason('');
      await fetchDisputes();
    } catch (err) {
      setActionError(err.message || 'Failed to create dispute.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleUpdateStatus = async (e) => {
    e.preventDefault();
    if (!selectedDispute || !resolutionReason.trim()) return;
    setIsSubmitting(true);
    setActionError(null);
    try {
      const disputeCode = selectedDispute.dispute_code || selectedDispute.id;
      const payload = {
        status: targetStatus,
        reason: resolutionReason.trim(),
      };
      if (targetStatus === 'REVERSED' && executeRefund) {
        payload.refund_order = true;
      }
      await disputesApi.updateStatus(disputeCode, payload);
      setSuccessMsg(`Dispute ${disputeCode} transitioned to ${targetStatus}.`);
      setIsDetailOpen(false);
      await fetchDisputes();
    } catch (err) {
      setActionError(err.message || 'Failed to update dispute status.');
    } finally {
      setIsSubmitting(false);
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
          `Reconciliation completed: Checked ${statsObj.checked || 0} voided purchases. Automatically refunded ${statsObj.refunded || 0} orders (skipped ${statsObj.skipped || 0} already processed).`
        );
        await fetchDisputes();
      } else {
        setError(res?.message || 'Failed to reconcile voided purchases.');
      }
    } catch (err) {
      setError(err?.message || 'Failed to connect to Google Play reconciliation service.');
    } finally {
      setIsReconciling(false);
    }
  };

  const getStatusBadgeVariant = (st) => {
    const s = String(st || '').toUpperCase();
    if (s === 'OPEN') return 'warning';
    if (s === 'IN_REVIEW' || s === 'UNDER_REVIEW') return 'primary';
    if (s === 'RESOLVED' || s === 'UPHELD') return 'success';
    if (s === 'REVERSED' || s === 'REFUNDED') return 'danger';
    if (s === 'DISMISSED') return 'neutral';
    return 'neutral';
  };

  const getTabCount = (tabId) => {
    if (tabId === 'ALL') return stats.total || totalCount;
    if (tabId === 'OPEN') return stats.open || 0;
    if (tabId === 'IN_REVIEW') return stats.in_review || 0;
    if (tabId === 'RESOLVED') return stats.resolved || 0;
    if (tabId === 'REVERSED') return (stats.reversed || 0) + (stats.refunded || 0);
    if (tabId === 'DISMISSED') return stats.dismissed || 0;
    return 0;
  };

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            <RotateCcw className="w-5 h-5 text-indigo-600" />
            Refunds & Customer Disputes
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            Review customer claims, investigate voucher discrepancies, and execute authoritative case resolutions.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {canWrite && (
            <Button
              size="sm"
              variant="outline"
              icon={RotateCcw}
              onClick={handleReconcileRefunds}
              disabled={isReconciling || isLoading}
            >
              {isReconciling ? 'Reconciling...' : 'Reconcile Google Play'}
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
            onClick={fetchDisputes}
            disabled={isLoading}
          >
            Refresh
          </Button>
          {canWrite && (
            <Button size="sm" icon={Plus} onClick={() => setIsNewModalOpen(true)}>
              Open Dispute
            </Button>
          )}
        </div>
      </div>

      {/* Metric Summary Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
        <Card className="border-slate-200">
          <CardBody className="p-3.5 sm:p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-500">Total Cases</span>
              <FileText className="w-4 h-4 text-slate-400" />
            </div>
            <p className="text-xl sm:text-2xl font-bold text-slate-900 mt-1">
              {stats.total || totalCount}
            </p>
            <span className="text-[11px] text-slate-400">All registered dispute claims</span>
          </CardBody>
        </Card>

        <Card className="border-amber-200 bg-amber-50/20">
          <CardBody className="p-3.5 sm:p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-amber-700">Open Cases</span>
              <AlertCircle className="w-4 h-4 text-amber-500" />
            </div>
            <p className="text-xl sm:text-2xl font-bold text-amber-900 mt-1">
              {stats.open}
            </p>
            <span className="text-[11px] text-amber-600">Pending admin review</span>
          </CardBody>
        </Card>

        <Card className="border-blue-200 bg-blue-50/20">
          <CardBody className="p-3.5 sm:p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-blue-700">In Review</span>
              <Clock className="w-4 h-4 text-blue-500" />
            </div>
            <p className="text-xl sm:text-2xl font-bold text-blue-900 mt-1">
              {stats.in_review}
            </p>
            <span className="text-[11px] text-blue-600">Under active investigation</span>
          </CardBody>
        </Card>

        <Card className="border-emerald-200 bg-emerald-50/20">
          <CardBody className="p-3.5 sm:p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-emerald-700">Closed / Resolved</span>
              <CheckCircle2 className="w-4 h-4 text-emerald-500" />
            </div>
            <p className="text-xl sm:text-2xl font-bold text-emerald-900 mt-1">
              {(stats.resolved || 0) + (stats.reversed || 0) + (stats.dismissed || 0)}
            </p>
            <span className="text-[11px] text-emerald-600">Upheld, reversed, or dismissed</span>
          </CardBody>
        </Card>
      </div>

      {/* Notifications */}
      {error && (
        <AlertBanner
          variant="error"
          title="Disputes Error"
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
            <strong>View-Only Role:</strong> You can inspect dispute records. Only Super Admin, Support Agents, and Operators can create or resolve disputes.
          </span>
        </div>
      )}

      {/* Controls Card */}
      <Card>
        <CardBody className="p-4 space-y-3">
          {/* Status Tabs with Counts */}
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
                placeholder="Search disputes by Case ID, Order Code, User ID, or Reason..."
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
              {filteredDisputes.length} {filteredDisputes.length === 1 ? 'case' : 'cases'}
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

      {/* Disputes Table */}
      <Card>
        {isLoading ? (
          <div className="flex items-center justify-center p-12">
            <LoadingSpinner size="lg" />
          </div>
        ) : filteredDisputes.length === 0 ? (
          <div className="p-12 text-center text-slate-500">
            <AlertCircle className="w-10 h-10 text-slate-300 mx-auto mb-3" />
            <p className="text-sm font-medium text-slate-700">No Disputes Found</p>
            <p className="text-xs text-slate-500 mt-1">
              {activeTab !== 'ALL'
                ? `No disputes currently in '${activeTab}' status.`
                : 'Zero customer disputes recorded in the system.'}
            </p>
          </div>
        ) : (
          <>
            <Table>
              <TableHead>
                <tr>
                  <TableCell isHeader>Case ID</TableCell>
                  <TableCell isHeader>Order Code</TableCell>
                  <TableCell isHeader>User</TableCell>
                  <TableCell isHeader>Category & Reason</TableCell>
                  <TableCell isHeader className="text-right">Amount (BDT)</TableCell>
                  <TableCell isHeader>Status</TableCell>
                  <TableCell isHeader>Opened At</TableCell>
                  <TableCell isHeader className="text-right">Actions</TableCell>
                </tr>
              </TableHead>
              <TableBody>
                {filteredDisputes.map((d, idx) => {
                  const code = d.dispute_code || d.id || `DSP-${idx}`;
                  const orderCode = d.order_code || d.order_id || 'N/A';
                  const gpaId = d.order_id && d.order_id !== orderCode ? d.order_id : null;
                  const uid = d.user_id || d.telegram_id || 'N/A';
                  const displayName = d.user_name || d.display_name;
                  const username = d.username ? String(d.username).replace(/^@/, '') : null;
                  const createdStr = d.created_at ? d.created_at.slice(0, 16) : 'N/A';
                  const isRefund = Boolean(d.is_order_refund || d.category === 'ORDER_REFUND' || code.startsWith('REF-'));
                  const amountPaisa = d.reversed_paisa ?? d.amount_paisa ?? d.reward_paisa ?? 0;
                  const amountBdt = typeof d.amount_bdt === 'number' ? d.amount_bdt : (amountPaisa / 100);

                  return (
                    <TableRow key={code || `disp-${idx}`} className="hover:bg-slate-50/50">
                      <TableCell className="font-mono text-xs font-semibold text-slate-900">
                        <div className="flex items-center gap-1.5">
                          {isRefund ? (
                            <RotateCcw className="w-3.5 h-3.5 text-rose-500 shrink-0" />
                          ) : (
                            <AlertCircle className="w-3.5 h-3.5 text-amber-500 shrink-0" />
                          )}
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
                          <span className={`inline-block font-semibold px-1.5 py-0.5 rounded text-[10px] ${
                            isRefund ? 'bg-rose-100 text-rose-800' : 'bg-slate-100 text-slate-800'
                          }`}>
                            {d.category || (isRefund ? 'ORDER_REFUND' : 'ORDER_DISPUTE')}
                          </span>
                          {d.refund_source && (
                            <span className="text-[10px] text-slate-500 font-mono">
                              ({d.refund_source})
                            </span>
                          )}
                        </div>
                        <span className="text-slate-500 truncate block mt-0.5" title={d.reason}>{d.reason}</span>
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs font-bold">
                        {amountPaisa > 0 ? (
                          <span className={isRefund ? 'text-rose-600' : 'text-slate-900'}>
                            ৳{amountBdt.toFixed(2)}
                          </span>
                        ) : (
                          <span className="text-slate-400 font-normal">—</span>
                        )}
                      </TableCell>
                      <TableCell>
                        <Badge variant={getStatusBadgeVariant(d.status)} dot>
                          {d.status || 'OPEN'}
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
                          onClick={() => handleOpenDetail(d)}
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
                  Showing page {page} of {totalPages} ({totalCount} total cases)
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

      {/* Dispute Detail & Resolution Modal */}
      <Modal
        isOpen={isDetailOpen}
        onClose={() => setIsDetailOpen(false)}
        title={`Dispute Case: ${selectedDispute?.dispute_code || selectedDispute?.id || ''}`}
        maxWidth="max-w-xl"
      >
        {selectedDispute && (
          <div className="space-y-4">
            {actionError && (
              <AlertBanner
                variant="error"
                title="Action Error"
                message={actionError}
                onClose={() => setActionError(null)}
              />
            )}

            {/* Case Overview Details */}
            <div className="bg-slate-50 p-3.5 rounded-lg border border-slate-100 text-xs space-y-2">
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <span className="text-slate-400 block text-[10px] uppercase font-medium">Target Order</span>
                  <div className="flex items-center gap-1.5 mt-0.5">
                    <strong className="text-slate-900 font-mono text-sm">{selectedDispute.order_code || 'N/A'}</strong>
                    {selectedDispute.order_code && (
                      <button
                        type="button"
                        onClick={() => handleCopy(selectedDispute.order_code, 'order')}
                        className="text-slate-400 hover:text-slate-600 p-0.5 rounded"
                        title="Copy order code"
                      >
                        {copiedField === 'order' ? <Check className="w-3.5 h-3.5 text-emerald-600" /> : <Copy className="w-3.5 h-3.5" />}
                      </button>
                    )}
                  </div>
                  {selectedDispute.order_id && selectedDispute.order_id !== selectedDispute.order_code && (
                    <div className="flex items-center gap-1 text-[11px] text-slate-500 font-mono mt-0.5">
                      <span className="truncate max-w-[180px]">GPA: {selectedDispute.order_id}</span>
                      <button
                        type="button"
                        onClick={() => handleCopy(selectedDispute.order_id, 'gpa')}
                        className="text-slate-400 hover:text-slate-600 p-0.5 rounded"
                        title="Copy GPA Order ID"
                      >
                        {copiedField === 'gpa' ? <Check className="w-3 h-3 text-emerald-600" /> : <Copy className="w-3 h-3" />}
                      </button>
                    </div>
                  )}
                </div>
                <div>
                  <span className="text-slate-400 block text-[10px] uppercase font-medium">User Profile</span>
                  <div className="font-semibold text-slate-900 text-xs mt-0.5">
                    {selectedDispute.user_name || selectedDispute.display_name || (selectedDispute.username ? `@${String(selectedDispute.username).replace(/^@/, '')}` : `User ${selectedDispute.user_id || selectedDispute.telegram_id || 'N/A'}`)}
                    {selectedDispute.username && (selectedDispute.user_name || selectedDispute.display_name) && (
                      <span className="text-brand-600 font-normal ml-1">(@{String(selectedDispute.username).replace(/^@/, '')})</span>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5 mt-0.5">
                    <span className="text-slate-500 font-mono text-xs">ID: {selectedDispute.user_id || selectedDispute.telegram_id || 'N/A'}</span>
                    {(selectedDispute.user_id || selectedDispute.telegram_id) && (
                      <button
                        type="button"
                        onClick={() => handleCopy(selectedDispute.user_id || selectedDispute.telegram_id, 'user')}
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
                  <span className="text-slate-400 block text-[10px] uppercase font-medium">Amount in BDT</span>
                  <strong className="text-rose-600 font-mono text-sm">
                    ৳{(((selectedDispute.reversed_paisa ?? selectedDispute.reward_paisa ?? selectedDispute.amount_paisa ?? 0) / 100)).toFixed(2)} BDT
                  </strong>
                  {(selectedDispute.reversed_paisa != null || selectedDispute.reward_paisa != null) && (
                    <span className="block text-[10px] text-slate-400 font-mono">
                      {selectedDispute.reversed_paisa ?? selectedDispute.reward_paisa} paisa
                    </span>
                  )}
                  {selectedDispute.unrecovered_paisa > 0 && (
                    <span className="block text-[10px] text-amber-600 font-medium mt-0.5">
                      Unrecovered: ৳{(selectedDispute.unrecovered_paisa / 100).toFixed(2)}
                    </span>
                  )}
                </div>
                <div>
                  <span className="text-slate-400 block text-[10px] uppercase font-medium">Refund Source / Origin</span>
                  <span className="text-slate-800 font-mono text-xs block mt-0.5">
                    {selectedDispute.refund_source || selectedDispute.category || 'MANUAL / DISPUTE'}
                  </span>
                </div>
              </div>

              <div className="pt-2 border-t border-slate-200/60 grid grid-cols-2 gap-2">
                <div>
                  <span className="text-slate-400 block text-[10px] uppercase font-medium">Opened By</span>
                  <span className="text-slate-700">{selectedDispute.opened_by_admin || selectedDispute.opened_by || 'System'}</span>
                </div>
                <div>
                  <span className="text-slate-400 block text-[10px] uppercase font-medium">Current Status</span>
                  <Badge variant={getStatusBadgeVariant(selectedDispute.status)} dot>
                    {selectedDispute.status || 'OPEN'}
                  </Badge>
                </div>
              </div>

              <div className="pt-2 border-t border-slate-200/60">
                <span className="text-slate-400 block text-[10px] uppercase font-medium">Claim Reason / Refund Details</span>
                <p className="text-slate-800 whitespace-pre-wrap mt-0.5 font-sans">{selectedDispute.reason || selectedDispute.notes || 'No description provided.'}</p>
              </div>

              {selectedDispute.resolution_reason && (
                <div className="pt-2 border-t border-slate-200/60 bg-emerald-50/50 p-2 rounded">
                  <span className="text-emerald-700 block text-[10px] uppercase font-medium">Resolution Notes</span>
                  <p className="text-emerald-900 whitespace-pre-wrap mt-0.5">{selectedDispute.resolution_reason}</p>
                </div>
              )}
            </div>

            {/* Resolution Form (Support Agent & Super Admin only for non-finalized cases) */}
            {canWrite && !selectedDispute.is_order_refund && !['REVERSED', 'REFUNDED', 'DISMISSED'].includes((selectedDispute.status || '').toUpperCase()) ? (
              <form onSubmit={handleUpdateStatus} className="space-y-3 pt-2 border-t border-slate-100">
                <h4 className="text-xs font-semibold text-slate-800 uppercase tracking-wide">
                  Transition Dispute Status
                </h4>

                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label htmlFor="dispute-target-status" className="block text-xs font-medium text-slate-700 mb-1">
                      New Status
                    </label>
                    <select
                      id="dispute-target-status"
                      value={targetStatus}
                      onChange={(e) => setTargetStatus(e.target.value)}
                      className="block w-full rounded-lg border border-slate-300 text-xs py-2 px-3 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500 disabled:bg-slate-50"
                      disabled={isSubmitting}
                    >
                      <option value="IN_REVIEW">In Review (Keep under investigation)</option>
                      <option value="RESOLVED">Resolved (Approve Claim)</option>
                      <option value="REVERSED">Reversed (Order Reversal)</option>
                      <option value="DISMISSED">Dismissed (Reject Claim)</option>
                    </select>
                  </div>
                </div>

                {targetStatus === 'REVERSED' && (
                  <div className="bg-rose-50 border border-rose-200 rounded-lg p-3 text-xs space-y-1.5">
                    <label className="flex items-center gap-2 cursor-pointer font-medium text-rose-900">
                      <input
                        type="checkbox"
                        checked={executeRefund}
                        onChange={(e) => setExecuteRefund(e.target.checked)}
                        className="rounded border-rose-300 text-rose-600 focus:ring-rose-500"
                      />
                      <span>Also execute order reward reversal in ledger</span>
                    </label>
                    <p className="text-[11px] text-rose-600 pl-5">
                      Atomically deducts credited reward amount from user balance and marks order as REFUNDED.
                    </p>
                  </div>
                )}

                <div>
                  <label htmlFor="dispute-resolution-reason" className="block text-xs font-medium text-slate-700 mb-1">
                    Administrative Resolution Notes (Min 3 characters)
                  </label>
                  <textarea
                    id="dispute-resolution-reason"
                    rows={2}
                    value={resolutionReason}
                    onChange={(e) => setResolutionReason(e.target.value)}
                    placeholder="Provide justification and audit details for this status resolution..."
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
                  <Button type="submit" disabled={isSubmitting}>
                    {isSubmitting ? 'Updating...' : `Transition to ${targetStatus}`}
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

      {/* Open New Dispute Modal */}
      <Modal
        isOpen={isNewModalOpen}
        onClose={() => setIsNewModalOpen(false)}
        title="Open Customer Dispute Case"
        maxWidth="max-w-md"
      >
        <form onSubmit={handleCreateDispute} className="space-y-4">
          {actionError && (
            <AlertBanner
              variant="error"
              title="Creation Error"
              message={actionError}
              onClose={() => setActionError(null)}
            />
          )}

          <Input
            label="Target Order Code"
            id="new-order-code"
            value={newOrderCode}
            onChange={(e) => setNewOrderCode(e.target.value)}
            placeholder="e.g. ORD-2026-XXXX"
            helperText="Order code of the transaction under dispute."
            required
            disabled={isSubmitting}
          />

          <div>
            <label htmlFor="new-dispute-category" className="block text-xs font-medium text-slate-700 mb-1">
              Category
            </label>
            <select
              id="new-dispute-category"
              value={newCategory}
              onChange={(e) => setNewCategory(e.target.value)}
              className="block w-full rounded-lg border border-slate-300 text-sm py-2 px-3 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500 disabled:bg-slate-50"
              disabled={isSubmitting}
            >
              <option value="ORDER_DISPUTE">Order & Voucher Code Dispute</option>
              <option value="PAYMENT_UNVERIFIED">Payment Verification Discrepancy</option>
              <option value="ACCOUNT_ISSUE">Account & Balance Discrepancy</option>
              <option value="OTHER">Other Administrative Review</option>
            </select>
          </div>

          <div>
            <label htmlFor="new-dispute-reason" className="block text-xs font-medium text-slate-700 mb-1">
              Dispute Reason / Claim Justification
            </label>
            <textarea
              id="new-dispute-reason"
              rows={3}
              value={newReason}
              onChange={(e) => setNewReason(e.target.value)}
              placeholder="State customer claim, reported issue with code/transaction, or verification discrepancy..."
              className="block w-full rounded-lg border border-slate-300 text-sm p-3 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500 disabled:bg-slate-50"
              required
              disabled={isSubmitting}
            />
          </div>

          <div className="flex items-center justify-end gap-2 pt-3 border-t border-slate-100">
            <Button
              type="button"
              variant="ghost"
              onClick={() => setIsNewModalOpen(false)}
              disabled={isSubmitting}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={isSubmitting}>
              {isSubmitting ? 'Opening...' : 'Open Dispute Case'}
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
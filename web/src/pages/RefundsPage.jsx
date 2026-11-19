import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  RotateCcw,
  AlertCircle,
  Search,
  Filter,
  CheckCircle2,
  XCircle,
  Clock,
  Plus,
  RefreshCw,
  ExternalLink,
  ShieldAlert,
  FileText,
  User,
} from 'lucide-react';
import { Card, CardHeader, CardBody } from '../components/common/Card';
import { Table, TableHead, TableBody, TableRow, TableCell } from '../components/common/Table';
import { Badge } from '../components/common/Badge';
import { Button } from '../components/common/Button';
import { Input } from '../components/common/Input';
import { Modal } from '../components/common/Modal';
import { AlertBanner } from '../components/common/AlertBanner';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { disputesApi, getCachedUser } from '../api/client';

const STATUS_TABS = [
  { id: 'ALL', label: 'All Cases' },
  { id: 'OPEN', label: 'Open' },
  { id: 'IN_REVIEW', label: 'In Review' },
  { id: 'RESOLVED', label: 'Resolved' },
  { id: 'REVERSED', label: 'Reversed' },
  { id: 'DISMISSED', label: 'Dismissed' },
];

export function RefundsPage() {
  const [disputes, setDisputes] = useState([]);
  const [totalCount, setTotalCount] = useState(0);
  const [activeTab, setActiveTab] = useState('ALL');
  const [searchQuery, setSearchQuery] = useState('');
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);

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

  const fetchDisputes = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const res = await disputesApi.list({
        status: activeTab,
        limit: 50,
      });
      if (res && res.disputes) {
        setDisputes(res.disputes);
        setTotalCount(res.total || res.disputes.length);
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
  }, [activeTab]);

  useEffect(() => {
    fetchDisputes();
  }, [fetchDisputes]);

  // Client-side search filtering
  const filteredDisputes = useMemo(() => {
    if (!searchQuery.trim()) return disputes;
    const q = searchQuery.toLowerCase().trim();
    return disputes.filter((d) => {
      const code = String(d.dispute_code || d.id || '').toLowerCase();
      const order = String(d.order_code || d.order_id || '').toLowerCase();
      const user = String(d.user_id || d.telegram_id || d.username || '').toLowerCase();
      const reason = String(d.reason || '').toLowerCase();
      return code.includes(q) || order.includes(q) || user.includes(q) || reason.includes(q);
    });
  }, [disputes, searchQuery]);

  const handleOpenDetail = (dispute) => {
    setSelectedDispute(dispute);
    setTargetStatus(dispute.status === 'OPEN' ? 'RESOLVED' : 'IN_REVIEW');
    setResolutionReason('');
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
        order_code: newOrderCode.trim(),
        reason: newReason.trim(),
        category: newCategory,
      });
      setSuccessMsg(`Dispute created successfully for order ${newOrderCode.trim()}.`);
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
      await disputesApi.updateStatus(disputeCode, {
        status: targetStatus,
        reason: resolutionReason.trim(),
      });
      setSuccessMsg(`Dispute ${disputeCode} transitioned to ${targetStatus}.`);
      setIsDetailOpen(false);
      await fetchDisputes();
    } catch (err) {
      setActionError(err.message || 'Failed to update dispute status.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const getStatusBadgeVariant = (st) => {
    const s = String(st || '').toUpperCase();
    if (s === 'OPEN') return 'warning';
    if (s === 'IN_REVIEW') return 'primary';
    if (s === 'RESOLVED') return 'success';
    if (s === 'REVERSED') return 'danger';
    if (s === 'DISMISSED') return 'neutral';
    return 'neutral';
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
            Review customer disputes, investigate rejected voucher claims, and execute status resolutions.
          </p>
        </div>
        <div className="flex items-center gap-2">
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
            <strong>View-Only Role:</strong> You can inspect dispute records. Only Super Admin and Support Agents can modify dispute statuses.
          </span>
        </div>
      )}

      {/* Controls Card */}
      <Card>
        <CardBody className="p-4 space-y-3">
          {/* Status Tabs */}
          <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-100 pb-3">
            {STATUS_TABS.map((tab) => (
              <button
                key={tab.id}
                onClick={() => setActiveTab(tab.id)}
                className={`px-3 py-1.5 rounded-md text-xs font-medium transition-colors ${
                  activeTab === tab.id
                    ? 'bg-slate-900 text-white'
                    : 'text-slate-600 hover:bg-slate-100'
                }`}
              >
                {tab.label}
              </button>
            ))}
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
                className="w-full pl-9 pr-4 py-1.5 text-xs rounded-md border border-slate-200 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500"
              />
            </div>
            <span className="text-xs text-slate-400 font-medium">
              {filteredDisputes.length} {filteredDisputes.length === 1 ? 'case' : 'cases'}
            </span>
          </div>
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
                : 'Zero open disputes recorded in the system.'}
            </p>
          </div>
        ) : (
          <Table>
            <TableHead>
              <tr>
                <TableCell isHeader>Case ID</TableCell>
                <TableCell isHeader>Order Code</TableCell>
                <TableCell isHeader>User</TableCell>
                <TableCell isHeader>Category & Reason</TableCell>
                <TableCell isHeader>Status</TableCell>
                <TableCell isHeader>Opened At</TableCell>
                <TableCell isHeader className="text-right">Actions</TableCell>
              </tr>
            </TableHead>
            <TableBody>
              {filteredDisputes.map((d) => {
                const code = d.dispute_code || d.id || 'DSP-???';
                const orderCode = d.order_code || d.order_id || 'N/A';
                const uid = d.user_id || d.telegram_id || 'N/A';
                const createdStr = d.created_at ? d.created_at.slice(0, 16) : 'N/A';

                return (
                  <TableRow key={code} className="hover:bg-slate-50/50">
                    <TableCell className="font-mono text-xs font-semibold text-slate-900">
                      {code}
                    </TableCell>
                    <TableCell className="font-mono text-xs text-indigo-600">
                      {orderCode}
                    </TableCell>
                    <TableCell className="text-xs text-slate-600">
                      <div className="flex items-center gap-1 font-mono">
                        <User className="w-3 h-3 text-slate-400" />
                        {uid}
                      </div>
                    </TableCell>
                    <TableCell className="text-xs text-slate-700 max-w-xs truncate">
                      <span className="font-medium text-slate-900 block text-[11px]">
                        {d.category || 'ORDER_DISPUTE'}
                      </span>
                      <span className="text-slate-500 truncate block">{d.reason}</span>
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
                  <strong className="text-slate-900 font-mono text-sm">{selectedDispute.order_code || 'N/A'}</strong>
                </div>
                <div>
                  <span className="text-slate-400 block text-[10px] uppercase font-medium">User Identifier</span>
                  <strong className="text-slate-900 font-mono text-sm">{selectedDispute.user_id || selectedDispute.telegram_id || 'N/A'}</strong>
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
                <span className="text-slate-400 block text-[10px] uppercase font-medium">Claim Reason</span>
                <p className="text-slate-800 whitespace-pre-wrap mt-0.5">{selectedDispute.reason}</p>
              </div>

              {selectedDispute.resolution_reason && (
                <div className="pt-2 border-t border-slate-200/60 bg-emerald-50/50 p-2 rounded">
                  <span className="text-emerald-700 block text-[10px] uppercase font-medium">Resolution Notes</span>
                  <p className="text-emerald-900 whitespace-pre-wrap mt-0.5">{selectedDispute.resolution_reason}</p>
                </div>
              )}
            </div>

            {/* Resolution Form (Support Agent & Super Admin only) */}
            {canWrite ? (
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
                      <option value="IN_REVIEW">In Review</option>
                      <option value="RESOLVED">Resolved (Approve Claim)</option>
                      <option value="REVERSED">Reversed</option>
                      <option value="DISMISSED">Dismissed (Reject Claim)</option>
                    </select>
                  </div>
                </div>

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

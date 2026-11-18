import React, { useState, useEffect, useCallback } from 'react';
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
import { ordersApi } from '../api/client';

const STATUS_TABS = [
  { key: 'ALL', label: 'All Orders' },
  { key: 'PENDING_REVIEW', label: 'Pending Review' },
  { key: 'APPROVED', label: 'Approved' },
  { key: 'REJECTED', label: 'Rejected' },
];

export function OrdersPage() {
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [itemTypeFilter, setItemTypeFilter] = useState('ALL');
  const [searchInput, setSearchInput] = useState('');
  const [searchTerm, setSearchTerm] = useState('');

  const [orders, setOrders] = useState([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const limit = 20;

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [actionSuccess, setActionSuccess] = useState(null);

  // Detail & Action Modal state
  const [selectedOrder, setSelectedOrder] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [rewardInput, setRewardInput] = useState('');
  const [reviewNote, setReviewNote] = useState('');
  const [actionError, setActionError] = useState(null);

  const fetchOrders = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await ordersApi.list({
        status: statusFilter,
        item_type: itemTypeFilter,
        search: searchTerm,
        limit,
        offset,
      });

      if (res.ok) {
        setOrders(res.orders || []);
        setTotal(res.total || 0);
      } else {
        setError(res.message || 'Failed to retrieve orders from database.');
      }
    } catch (err) {
      setError(err?.message || 'Network error fetching orders.');
    } finally {
      setLoading(false);
    }
  }, [statusFilter, itemTypeFilter, searchTerm, offset]);

  useEffect(() => {
    fetchOrders();
  }, [fetchOrders]);

  const handleSearchSubmit = (e) => {
    e.preventDefault();
    setOffset(0);
    setSearchTerm(searchInput.trim());
  };

  const handleOpenDetail = async (orderCode) => {
    setSelectedOrder(null);
    setDetailLoading(true);
    setActionError(null);
    try {
      const res = await ordersApi.get(orderCode);
      if (res.ok && res.order) {
        setSelectedOrder(res.order);
        // Pre-fill suggested reward if present
        const amt = res.order.reward_amount_bdt || res.order.amount_bdt || 0;
        setRewardInput(amt > 0 ? String(amt) : '');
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
      case 'REJECTED':
        return <Badge variant="danger" dot>Rejected</Badge>;
      default:
        return <Badge variant="neutral">{status}</Badge>;
    }
  };

  // 60-day eligibility check helper (2 calendar months)
  const isOrderExpired = (purchaseDateStr) => {
    if (!purchaseDateStr) return false;
    try {
      const pDate = new Date(purchaseDateStr);
      if (isNaN(pDate.getTime())) return false;
      const diffMs = Date.now() - pDate.getTime();
      const diffDays = diffMs / (1000 * 60 * 60 * 24);
      return diffDays > 60;
    } catch {
      return false;
    }
  };

  const getDaysAgo = (dateStr) => {
    if (!dateStr) return 'N/A';
    try {
      const d = new Date(dateStr);
      if (isNaN(d.getTime())) return dateStr;
      const days = Math.floor((Date.now() - d.getTime()) / (1000 * 60 * 60 * 24));
      return `${days}d ago`;
    } catch {
      return dateStr;
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight">Order Management</h2>
          <p className="text-xs text-slate-500 mt-1">
            Server-side search, 60-day eligibility boundary enforcement, and double-entry ledger credits.
          </p>
        </div>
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

      <Card>
        {/* Filters and Search Bar */}
        <div className="p-4 border-b border-slate-100 flex flex-col md:flex-row gap-3 items-center justify-between">
          <div className="flex flex-wrap gap-2 w-full md:w-auto">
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
          </div>

          {/* Search form */}
          <form onSubmit={handleSearchSubmit} className="w-full md:w-72 flex gap-2">
            <Input
              icon={Search}
              placeholder="Order code or User ID..."
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
            />
            <Button size="sm" type="submit" variant="primary">
              Filter
            </Button>
          </form>
        </div>

        {/* Orders Table */}
        {loading ? (
          <div className="py-16 flex justify-center">
            <LoadingSpinner size="lg" text="Querying orders from database..." />
          </div>
        ) : orders.length === 0 ? (
          <EmptyState
            title="No orders found"
            description={searchTerm ? `No orders matched search term "${searchTerm}".` : 'No orders in this category.'}
            actionLabel="Reset Filters"
            onAction={() => {
              setStatusFilter('ALL');
              setItemTypeFilter('ALL');
              setSearchInput('');
              setSearchTerm('');
              setOffset(0);
            }}
          />
        ) : (
          <>
            <Table>
              <TableHead>
                <tr>
                  <TableCell isHeader>Order Code</TableCell>
                  <TableCell isHeader>User ID</TableCell>
                  <TableCell isHeader>Item Type</TableCell>
                  <TableCell isHeader>Order Value</TableCell>
                  <TableCell isHeader>Reward (BDT)</TableCell>
                  <TableCell isHeader>Purchase Date</TableCell>
                  <TableCell isHeader>Status</TableCell>
                  <TableCell isHeader className="text-right">Actions</TableCell>
                </tr>
              </TableHead>
              <TableBody>
                {orders.map((order) => {
                  const expired = order.status === 'PENDING_REVIEW' && isOrderExpired(order.purchase_date);
                  const orderVal = order.rounded_amount != null
                    ? Number(order.rounded_amount).toFixed(2)
                    : (order.list_price != null
                      ? Number(order.list_price).toFixed(2)
                      : (order.order_value_usd ? Number(order.order_value_usd).toFixed(2) : '0.00'));
                  const orderCurr = order.currency || 'USD';
                  return (
                    <TableRow key={order.order_code}>
                      <TableCell className="font-mono font-medium text-slate-900">
                        {order.order_code}
                      </TableCell>
                      <TableCell className="font-mono text-xs text-brand-600">
                        {order.user_id}
                      </TableCell>
                      <TableCell>
                        <Badge
                          variant={order.item_type === 'GPC' ? 'primary' : 'neutral'}
                          size="sm"
                        >
                          {order.item_type || 'GPC'}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-slate-700">
                        {orderVal} {orderCurr}
                      </TableCell>
                      <TableCell className="font-semibold text-slate-900">
                        ৳{order.reward_amount_bdt ? Number(order.reward_amount_bdt).toFixed(2) : '0.00'}
                      </TableCell>
                      <TableCell>
                        <div className="flex items-center gap-1 text-xs text-slate-600">
                          <Calendar className="w-3.5 h-3.5 text-slate-400" />
                          <span>{order.purchase_date || 'N/A'}</span>
                          {expired && (
                            <span className="text-rose-600 font-semibold ml-1 inline-flex items-center" title="Older than 60 days eligibility boundary">
                              <AlertTriangle className="w-3 h-3 mr-0.5" />
                              &gt;60d
                            </span>
                          )}
                        </div>
                      </TableCell>
                      <TableCell>{getStatusBadge(order.status)}</TableCell>
                      <TableCell className="text-right">
                        <Button
                          size="sm"
                          variant="ghost"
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

            {/* 60-day purchase date alert */}
            {selectedOrder.status === 'PENDING_REVIEW' && isOrderExpired(selectedOrder.purchase_date) && (
              <AlertBanner
                variant="warning"
                title="60-Day Eligibility Boundary Exceeded"
                message="This purchase date is older than 60 days (2 calendar months). According to policy, expired receipts must be rejected."
              />
            )}

            {/* Order Details Grid */}
            <div className="grid grid-cols-2 gap-3 text-xs bg-slate-50 p-3 rounded-xl border border-slate-200">
              <div>
                <span className="text-slate-400 block">User Telegram ID</span>
                <span className="font-mono font-medium text-slate-800">{selectedOrder.user_id}</span>
              </div>
              <div>
                <span className="text-slate-400 block">Current Status</span>
                <div>{getStatusBadge(selectedOrder.status)}</div>
              </div>
              <div>
                <span className="text-slate-400 block">Item Classification</span>
                <span className="font-semibold text-slate-800">
                  {selectedOrder.item_type || 'GPC'}
                </span>
              </div>
              <div>
                <span className="text-slate-400 block">Purchase Date</span>
                <span className="font-semibold text-slate-800">{selectedOrder.purchase_date || 'N/A'}</span>
              </div>
              <div>
                <span className="text-slate-400 block">Order Value</span>
                <span className="font-semibold text-slate-800">
                  {selectedOrder.rounded_amount != null
                    ? Number(selectedOrder.rounded_amount).toFixed(2)
                    : (selectedOrder.list_price != null
                      ? Number(selectedOrder.list_price).toFixed(2)
                      : (selectedOrder.order_value_usd ? Number(selectedOrder.order_value_usd).toFixed(2) : '0.00'))} {selectedOrder.currency || 'USD'}
                </span>
              </div>
              <div>
                <span className="text-slate-400 block">Submitted At</span>
                <span className="text-slate-600">{selectedOrder.created_at || 'N/A'}</span>
              </div>
            </div>

            {/* Attachment preview if present */}
            {selectedOrder.receipt_screenshots && selectedOrder.receipt_screenshots.length > 0 ? (
              <div className="border border-slate-200 rounded-xl p-3 bg-white space-y-3">
                <span className="text-xs font-semibold text-slate-700 block mb-1">
                  Receipt Screenshots ({selectedOrder.receipt_screenshots.length} uploaded)
                </span>
                <div className="space-y-3">
                  {selectedOrder.receipt_screenshots.map((scr, idx) => (
                    <div key={scr.id || idx} className="border border-slate-100 rounded-lg p-2 bg-slate-50">
                      <div className="flex items-center justify-between text-xs text-slate-600 mb-1">
                        <span className="font-medium font-mono">#{idx + 1} {scr.file_name || `screenshot_${idx + 1}.jpg`}</span>
                        {scr.file_size ? <span className="text-slate-400">{(scr.file_size / 1024).toFixed(1)} KB</span> : null}
                        {(scr.url || scr.file_path) && (
                          <a
                            href={scr.url || scr.file_path}
                            target="_blank"
                            rel="noreferrer"
                            className="text-brand-600 hover:text-brand-700 inline-flex items-center text-xs ml-2"
                          >
                            Open Full <ExternalLink className="w-3 h-3 ml-1" />
                          </a>
                        )}
                      </div>
                      {(scr.url || scr.file_path) && (
                        <img
                          src={scr.url || scr.file_path}
                          alt={`Receipt ${idx + 1}`}
                          className="max-h-48 w-auto mx-auto rounded object-contain border border-slate-200"
                        />
                      )}
                    </div>
                  ))}
                </div>
              </div>
            ) : selectedOrder.screenshot_url ? (
              <div className="border border-slate-200 rounded-xl p-3 bg-white">
                <span className="text-xs font-semibold text-slate-700 block mb-2 flex items-center justify-between">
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
            ) : null}

            {/* Review Note / Action Form if Pending */}
            {(selectedOrder.status === 'PENDING_REVIEW' || selectedOrder.status === 'PENDING_VERIFICATION') ? (
              <div className="space-y-3 pt-2 border-t border-slate-100">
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
                    variant="primary"
                    onClick={handleApprove}
                    disabled={submitting || isOrderExpired(selectedOrder.purchase_date)}
                  >
                    <CheckCircle2 className="w-4 h-4 mr-1.5" />
                    {submitting ? 'Processing...' : 'Approve & Credit BDT'}
                  </Button>
                </div>
              </div>
            ) : (
              <div className="p-3 bg-slate-50 rounded-xl text-xs text-slate-600">
                <span className="font-semibold block text-slate-700">Archived Decision:</span>
                <p className="mt-1">
                  Status: <strong>{selectedOrder.status}</strong>
                  {selectedOrder.review_note && ` • Note: "${selectedOrder.review_note}"`}
                  {selectedOrder.reviewed_by && ` • Reviewer ID: ${selectedOrder.reviewed_by}`}
                </p>
              </div>
            )}
          </div>
        </Modal>
      )}
    </div>
  );
}

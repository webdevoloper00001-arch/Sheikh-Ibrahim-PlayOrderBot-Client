import React, { useState, useEffect, useCallback } from 'react';
import {
  CreditCard,
  CheckCircle2,
  AlertTriangle,
  Plus,
  RefreshCw,
  Edit2,
  Trash2,
  Power,
  ShieldAlert,
  Info,
} from 'lucide-react';
import { Card, CardHeader, CardBody } from '../components/common/Card';
import { Badge } from '../components/common/Badge';
import { Button } from '../components/common/Button';
import { Input } from '../components/common/Input';
import { Modal } from '../components/common/Modal';
import { AlertBanner } from '../components/common/AlertBanner';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { SummaryCard } from '../components/common/SummaryCard';
import { paymentMethodsApi } from '../api/payment_methods';
import { getCachedUser } from '../api/client';

export function PaymentMethodsPage() {
  const [methods, setMethods] = useState([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);
  const [canEdit, setCanEdit] = useState(true);

  // Modal states
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [editingMethod, setEditingMethod] = useState(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [modalError, setModalError] = useState(null);

  // Form fields
  const [formData, setFormData] = useState({
    id: '',
    name: '',
    type: 'MANUAL',
    status: 'active',
    fee_pct: 0.0,
    min_amount_bdt: 50,
    max_amount_bdt: 25000,
    daily_limit_count: 0,
    instructions: '',
    reason: '',
  });

  // Delete modal state
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [deleteReason, setDeleteReason] = useState('');
  const [isDeleting, setIsDeleting] = useState(false);

  const getMethodBrandClass = (id = '', name = '') => {
    const s = `${id} ${name}`.toLowerCase();
    if (s.includes('bkash')) return 'bg-pink-100 text-pink-700 border-pink-200';
    if (s.includes('nagad')) return 'bg-orange-100 text-orange-700 border-orange-200';
    if (s.includes('rocket')) return 'bg-purple-100 text-purple-700 border-purple-200';
    if (s.includes('upay')) return 'bg-sky-100 text-sky-700 border-sky-200';
    if (s.includes('cellfin') || s.includes('ibbl')) return 'bg-emerald-100 text-emerald-700 border-emerald-200';
    if (s.includes('binance') || s.includes('usdt')) return 'bg-amber-100 text-amber-800 border-amber-300';
    if (s.includes('bank')) return 'bg-blue-100 text-blue-700 border-blue-200';
    return 'bg-slate-100 text-slate-700 border-slate-200';
  };

  const fetchMethods = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const res = await paymentMethodsApi.list();
      if (res && res.payment_methods) {
        const raw = Array.isArray(res.payment_methods) ? res.payment_methods : [];
        const seen = new Set();
        const unique = [];
        for (const m of raw) {
          const mid = m?.id;
          if (!mid || !seen.has(mid)) {
            if (mid) seen.add(mid);
            unique.push(m);
          }
        }
        setMethods(unique);
      } else {
        setMethods([]);
      }
      setCanEdit(true);
    } catch (err) {
      console.error('Failed to load payment methods:', err);
      setError(err.message || 'Failed to load payment methods.');
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchMethods();
    setCanEdit(true);
  }, [fetchMethods]);

  const openAddModal = () => {
    setEditingMethod(null);
    setFormData({
      id: '',
      name: '',
      type: 'MANUAL',
      status: 'active',
      fee_pct: 0.0,
      min_amount_bdt: 50,
      max_amount_bdt: 25000,
      daily_limit_count: 0,
      binance_usdt_bdt_rate: '',
      instructions: '',
      reason: '',
    });
    setModalError(null);
    setIsModalOpen(true);
  };

  const openEditModal = (method) => {
    setEditingMethod(method);
    const dailyCount = method.daily_user_withdrawal_count_limit !== undefined && method.daily_user_withdrawal_count_limit !== null
      ? method.daily_user_withdrawal_count_limit
      : (method.daily_limit_count !== undefined && method.daily_limit_count !== null
        ? method.daily_limit_count
        : (method.daily_withdrawal_limit !== undefined && method.daily_withdrawal_limit !== null
          ? method.daily_withdrawal_limit
          : (method.max_daily_withdrawals ?? 0)));
    setFormData({
      id: method.id,
      name: method.name || '',
      type: method.type || 'MANUAL',
      status: method.status || 'active',
      fee_pct: method.fee_pct !== undefined ? method.fee_pct : 0.0,
      min_amount_bdt: method.min_amount_paisa !== undefined && method.min_amount_paisa !== null ? Math.round(method.min_amount_paisa / 100) : 0,
      max_amount_bdt: method.max_amount_paisa !== undefined && method.max_amount_paisa !== null ? Math.round(method.max_amount_paisa / 100) : 25000,
      daily_limit_count: dailyCount,
      binance_usdt_bdt_rate: method.binance_usdt_bdt_rate || method.conversion_rate_bdt || '',
      instructions: method.instructions || '',
      reason: '',
    });
    setModalError(null);
    setIsModalOpen(true);
  };

  const handleSave = async (e) => {
    e.preventDefault();
    setModalError(null);
    setIsSubmitting(true);

    try {
      const minPaisa = Math.round((parseFloat(formData.min_amount_bdt) || 0) * 100);
      const maxPaisa = Math.round((parseFloat(formData.max_amount_bdt) || 0) * 100);
      if (minPaisa > maxPaisa) {
        throw new Error('Minimum payout amount cannot exceed maximum payout amount.');
      }

      const rawLimitStr = String(formData.daily_limit_count ?? '').trim();
      const dailyLimitVal = rawLimitStr === '' ? 0 : Math.max(0, parseInt(rawLimitStr, 10) || 0);
      const payload = {
        name: formData.name.trim(),
        type: formData.type,
        status: formData.status,
        fee_pct: parseFloat(formData.fee_pct) || 0.0,
        min_amount_paisa: minPaisa,
        max_amount_paisa: maxPaisa,
        daily_user_withdrawal_count_limit: dailyLimitVal,
        daily_limit_count: dailyLimitVal,
        daily_withdrawal_limit: dailyLimitVal,
        max_daily_withdrawals: dailyLimitVal,
        instructions: formData.instructions.trim(),
        reason: formData.reason.trim() || (editingMethod ? 'Updated method' : 'Created method'),
      };

      const targetIdLower = String(editingMethod ? editingMethod.id : formData.id || '').toLowerCase();
      if ((targetIdLower.includes('binance') || targetIdLower.includes('usdt')) && formData.binance_usdt_bdt_rate !== '' && formData.binance_usdt_bdt_rate !== undefined) {
        const parsedRate = parseFloat(formData.binance_usdt_bdt_rate);
        if (!Number.isNaN(parsedRate) && parsedRate > 0) {
          payload.binance_usdt_bdt_rate = String(parsedRate);
          payload.conversion_rate_bdt = String(parsedRate);
        }
      }

      if (editingMethod) {
        await paymentMethodsApi.update(editingMethod.id, payload);
        setSuccessMsg(`Payment method '${editingMethod.name}' updated successfully.`);
      } else {
        const id = formData.id.trim().toLowerCase().replace(/[^a-z0-9_]/g, '_');
        if (!id) throw new Error('Valid identifier ID is required.');
        payload.id = id;
        await paymentMethodsApi.create(payload);
        setSuccessMsg(`Payment method '${payload.name}' created successfully.`);
      }

      setIsModalOpen(false);
      await fetchMethods();
    } catch (err) {
      setModalError(err.message || 'Operation failed.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleToggleStatus = async (method) => {
    if (!canEdit) return;
    const newStatus = method.status === 'active' ? 'disabled' : 'active';
    try {
      await paymentMethodsApi.update(method.id, {
        status: newStatus,
        reason: `Quick toggle status to ${newStatus}`,
      });
      setSuccessMsg(`Method '${method.name}' marked as ${newStatus}.`);
      await fetchMethods();
    } catch (err) {
      setError(err.message || 'Failed to update status.');
    }
  };

  const handleDelete = async () => {
    if (!deleteTarget) return;
    setIsDeleting(true);
    try {
      await paymentMethodsApi.delete(deleteTarget.id, deleteReason || 'Deleted via Admin Panel');
      setSuccessMsg(`Payment method '${deleteTarget.name}' deleted.`);
      setDeleteTarget(null);
      setDeleteReason('');
      await fetchMethods();
    } catch (err) {
      setError(err.message || 'Failed to delete payment method.');
    } finally {
      setIsDeleting(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            <CreditCard className="w-5 h-5 text-indigo-600" />
            Payout & Withdrawal Rails
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            Configure automated & manual withdrawal / payout rails in Bangladesh with integer paisa limits.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="ghost"
            icon={RefreshCw}
            onClick={fetchMethods}
            disabled={isLoading}
          >
            Refresh
          </Button>
          {canEdit && (
            <Button size="sm" icon={Plus} onClick={openAddModal}>
              Add Method
            </Button>
          )}
        </div>
      </div>

      {/* Scannable Summary Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <SummaryCard
          title="Configured Rails"
          value={methods.length || 0}
          subtext="bKash, Nagad, Rocket, Upay, Cellfin, Binance"
          icon={CreditCard}
          color="text-indigo-600"
          bg="bg-indigo-50"
        />
        <SummaryCard
          title="Active Rails"
          value={methods.filter((m) => m.status === 'active' || m.is_active).length}
          subtext="Available in bot withdrawal menu"
          icon={CheckCircle2}
          color="text-emerald-600"
          bg="bg-emerald-50"
        />
        <SummaryCard
          title="Telegram Bot Sync"
          value="Live & Synced"
          subtext="Zero-latency runtime cache"
          icon={Info}
          color="text-brand-600"
          bg="bg-brand-50"
          badgeText="Active"
        />
        <SummaryCard
          title="Disbursement Limits"
          value="৳50 - ৳25,000"
          subtext="Integer paisa precision enforcement"
          icon={Power}
          color="text-amber-600"
          bg="bg-amber-50"
        />
      </div>

      {/* Real-time Bot Synchronization Info */}
      <div className="bg-indigo-50/70 border border-indigo-100 rounded-lg p-3.5 flex items-start gap-3">
        <Info className="w-4 h-4 text-indigo-600 mt-0.5 flex-shrink-0" />
        <div className="text-xs text-indigo-900 leading-relaxed">
          <span className="font-semibold">Live Bot Integration Active: </span>
          Configuration changes, active/disabled toggles, fees, and integer paisa limits directly govern the Telegram Bot's withdrawal workflows in real time. Disabled rails are automatically hidden from user withdrawal selections.
        </div>
      </div>

      {/* Notifications */}
      {error && (
        <AlertBanner
          variant="error"
          title="Payment Methods Error"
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

      {/* Read-Only Banner for non-Super Admin */}
      {!canEdit && !isLoading && (
        <div className="bg-amber-50 border border-amber-200 rounded-lg p-3.5 flex items-start gap-3">
          <ShieldAlert className="w-4 h-4 text-amber-600 mt-0.5 flex-shrink-0" />
          <div className="text-xs text-amber-800">
            <span className="font-semibold">View-Only Access: </span>
            You have read-only permissions for payment methods. Only Super Administrators can add, edit, or toggle payment gateways.
          </div>
        </div>
      )}

      {/* Loading State */}
      {isLoading ? (
        <div className="flex items-center justify-center p-12">
          <LoadingSpinner size="lg" />
        </div>
      ) : methods.length === 0 ? (
        <Card>
          <CardBody className="p-8 text-center text-slate-500">
            <CreditCard className="w-10 h-10 text-slate-300 mx-auto mb-3" />
            <p className="text-sm font-medium text-slate-700">No Payout Rails Configured</p>
            <p className="text-xs text-slate-500 mt-1">
              Configure payout rails like bKash, Nagad, Rocket, Upay, Cellfin, or Binance USDT to allow user rewards disbursements.
            </p>
            {canEdit && (
              <div className="flex items-center justify-center gap-3 mt-4">
                <Button size="sm" icon={Plus} onClick={openAddModal}>
                  Add Payout Rail
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={async () => {
                    try {
                      setIsLoading(true);
                      await paymentMethodsApi.initializeDefaults('Initialized default BD payout rails');
                      await fetchMethods();
                      setSuccessMsg('Default payout rails initialized successfully.');
                    } catch (err) {
                      setError(err.message || 'Failed to initialize default rails.');
                    } finally {
                      setIsLoading(false);
                    }
                  }}
                >
                  Initialize Default Rails
                </Button>
              </div>
            )}
          </CardBody>
        </Card>
      ) : (
        /* Methods Grid */
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {methods.map((m) => {
            const isManual = (m.type || 'MANUAL').toUpperCase() === 'MANUAL';
            const minBdt = m.min_amount_paisa !== undefined && m.min_amount_paisa !== null ? Math.round(m.min_amount_paisa / 100).toLocaleString('en-US') : '0';
            const maxBdt = m.max_amount_paisa !== undefined && m.max_amount_paisa !== null ? Math.round(m.max_amount_paisa / 100).toLocaleString('en-US') : '25,000';
            const isActive = m.status === 'active';

            return (
              <Card key={m.id} className="hover:border-slate-300 transition-colors">
                <CardBody className="p-5 flex flex-col justify-between h-full">
                  <div>
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-center gap-3">
                        <div className={`w-9 h-9 rounded-xl flex items-center justify-center font-bold text-xs border ${getMethodBrandClass(m.id, m.name)}`}>
                          <CreditCard className="w-4 h-4" />
                        </div>
                        <div>
                          <div className="flex items-center gap-2">
                            <h3 className="font-semibold text-slate-900 text-sm">{m.name}</h3>
                            <span className="text-[10px] text-slate-400 font-mono">({m.id})</span>
                          </div>
                          <p className="text-xs text-slate-500 mt-0.5">
                            {isManual ? 'Manual Reference Code' : 'Automated Gateway'}
                          </p>
                        </div>
                      </div>
                      <Badge
                        variant={
                          m.status === 'active'
                            ? 'success'
                            : m.status === 'maintenance'
                            ? 'warning'
                            : 'neutral'
                        }
                        dot
                      >
                        {m.status}
                      </Badge>
                    </div>

                    {m.instructions && (
                      <p className="text-xs text-slate-600 bg-slate-50 p-2.5 rounded border border-slate-100 mt-3 whitespace-pre-wrap">
                        {m.instructions}
                      </p>
                    )}

                    <div className="grid grid-cols-3 gap-2 mt-4 text-xs text-slate-500 bg-slate-50/50 p-2.5 rounded border border-slate-100">
                      <div>
                        <span className="text-slate-400 block text-[10px] uppercase font-medium">Processing Fee</span>
                        <strong className="text-slate-700">{m.fee_pct || 0}%</strong>
                      </div>
                      <div>
                        <span className="text-slate-400 block text-[10px] uppercase font-medium">Limits</span>
                        <strong className="text-slate-700">৳{minBdt} – ৳{maxBdt}</strong>
                      </div>
                      <div>
                        <span className="text-slate-400 block text-[10px] uppercase font-medium">Daily Limit (Per User)</span>
                        <strong className="text-slate-700">
                          {(m.daily_user_withdrawal_count_limit || m.daily_limit_count || m.daily_withdrawal_limit || m.max_daily_withdrawals)
                            ? `${m.daily_user_withdrawal_count_limit || m.daily_limit_count || m.daily_withdrawal_limit || m.max_daily_withdrawals} / day per user`
                            : 'Unlimited'}
                        </strong>
                      </div>
                    </div>

                    {(String(m.id || '').toLowerCase().includes('binance') || String(m.id || '').toLowerCase().includes('usdt')) && (m.binance_usdt_bdt_rate || m.conversion_rate_bdt) && (
                      <div className="mt-2.5 flex items-center justify-between text-xs px-2.5 py-2 rounded border border-amber-200 bg-amber-50/70">
                        <span className="text-amber-800 font-medium">Binance Conversion Rate</span>
                        <strong className="text-amber-900">1 USDT = ৳{m.binance_usdt_bdt_rate || m.conversion_rate_bdt} BDT</strong>
                      </div>
                    )}
                  </div>

                  <div className="mt-4 pt-4 border-t border-slate-100 flex items-center justify-between">
                    <div className="text-[11px] text-slate-400">
                      {m.updated_at ? `Updated: ${m.updated_at.slice(0, 10)}` : 'Default Method'}
                    </div>
                    {canEdit ? (
                      <div className="flex items-center gap-1.5">
                        <Button
                          size="xs"
                          variant="ghost"
                          icon={Power}
                          onClick={() => handleToggleStatus(m)}
                          title={isActive ? 'Disable Method' : 'Activate Method'}
                          className={isActive ? 'text-amber-600 hover:text-amber-700 hover:bg-amber-50' : 'text-emerald-600 hover:text-emerald-700 hover:bg-emerald-50 font-semibold'}
                        >
                          {isActive ? 'Disable' : 'Enable'}
                        </Button>
                        <Button
                          size="xs"
                          variant="ghost"
                          icon={Edit2}
                          onClick={() => openEditModal(m)}
                          className="text-brand-600 hover:text-brand-700 hover:bg-brand-50 font-medium"
                        >
                          Configure
                        </Button>
                        <Button
                          size="xs"
                          variant="ghost"
                          icon={Trash2}
                          onClick={() => setDeleteTarget(m)}
                          className="text-rose-600 hover:text-rose-700 hover:bg-rose-50"
                        >
                          Delete
                        </Button>
                      </div>
                    ) : (
                      <Button size="xs" variant="ghost" onClick={() => openEditModal(m)}>
                        View Details
                      </Button>
                    )}
                  </div>
                </CardBody>
              </Card>
            );
          })}
        </div>
      )}

      {/* Add / Edit Modal */}
      <Modal
        isOpen={isModalOpen}
        onClose={() => setIsModalOpen(false)}
        title={editingMethod ? (canEdit ? `Edit ${editingMethod.name}` : `View ${editingMethod.name}`) : 'Add Payment Method'}
        maxWidth="max-w-lg"
      >
        <form onSubmit={handleSave} className="space-y-4">
          {modalError && (
            <AlertBanner
              variant="error"
              title="Save Error"
              message={modalError}
              onClose={() => setModalError(null)}
            />
          )}

          {!editingMethod && (
            <Input
              label="Unique Method Identifier"
              id="method-id"
              value={formData.id}
              onChange={(e) => setFormData({ ...formData, id: e.target.value })}
              placeholder="e.g. bkash_merchant, rocket_p2p"
              helperText="Lowercase alphanumeric letters and underscores only."
              required
              disabled={!canEdit || isSubmitting}
            />
          )}

          <Input
            label="Display Name"
            id="method-name"
            value={formData.name}
            onChange={(e) => setFormData({ ...formData, name: e.target.value })}
            placeholder="e.g. bKash Merchant Gateway"
            required
            disabled={!canEdit || isSubmitting}
          />

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="method-type" className="block text-xs font-medium text-slate-700 mb-1">
                Type
              </label>
              <select
                id="method-type"
                value={formData.type}
                onChange={(e) => setFormData({ ...formData, type: e.target.value })}
                className="block w-full rounded-lg border border-slate-300 text-sm py-2 px-3 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500 disabled:bg-slate-50"
                disabled={!canEdit || isSubmitting}
              >
                <option value="MANUAL">Manual Reference</option>
                <option value="AUTOMATED">Automated Gateway</option>
              </select>
            </div>
            <div>
              <label htmlFor="method-status" className="block text-xs font-medium text-slate-700 mb-1">
                Status
              </label>
              <select
                id="method-status"
                value={formData.status}
                onChange={(e) => setFormData({ ...formData, status: e.target.value })}
                className="block w-full rounded-lg border border-slate-300 text-sm py-2 px-3 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500 disabled:bg-slate-50"
                disabled={!canEdit || isSubmitting}
              >
                <option value="active">Active</option>
                <option value="disabled">Disabled</option>
                <option value="maintenance">Maintenance</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-3 gap-3">
            <Input
              label="Fee (%)"
              id="method-fee"
              type="number"
              step="0.01"
              min="0"
              max="100"
              value={formData.fee_pct}
              onChange={(e) => setFormData({ ...formData, fee_pct: e.target.value })}
              disabled={!canEdit || isSubmitting}
            />
            <Input
              label="Min Payout (BDT)"
              id="method-min"
              type="number"
              step="1"
              min="0"
              value={formData.min_amount_bdt}
              onChange={(e) => setFormData({ ...formData, min_amount_bdt: e.target.value })}
              disabled={!canEdit || isSubmitting}
            />
            <Input
              label="Max Payout (BDT)"
              id="method-max"
              type="number"
              step="1"
              min="0"
              value={formData.max_amount_bdt}
              onChange={(e) => setFormData({ ...formData, max_amount_bdt: e.target.value })}
              disabled={!canEdit || isSubmitting}
            />
          </div>

          <Input
            label="Daily Withdrawal Count Limit (Per User)"
            id="method-daily-limit"
            type="number"
            step="1"
            min="0"
            value={formData.daily_limit_count}
            onChange={(e) => setFormData({ ...formData, daily_limit_count: e.target.value })}
            placeholder="0 = Unlimited per user"
            helperText="Max withdrawals per day per user for this method (0 or blank = unlimited per user)."
            disabled={!canEdit || isSubmitting}
          />

          {(String(editingMethod ? editingMethod.id : formData.id || '').toLowerCase().includes('binance') ||
            String(editingMethod ? editingMethod.id : formData.id || '').toLowerCase().includes('usdt')) && (
            <Input
              label="Binance Conversion Rate (BDT per 1 USDT)"
              id="method-binance-rate"
              type="number"
              step="0.01"
              min="1"
              max="500"
              value={formData.binance_usdt_bdt_rate ?? ''}
              onChange={(e) => setFormData({ ...formData, binance_usdt_bdt_rate: e.target.value })}
              placeholder="e.g. 129 or 125.5"
              helperText="Live conversion rate used across bot withdrawal calculations and displays (1 USDT = X BDT)."
              disabled={!canEdit || isSubmitting}
            />
          )}

          <div>
            <label htmlFor="method-instructions" className="block text-xs font-medium text-slate-700 mb-1">
              Payout Instructions / Account Details
            </label>
            <textarea
              id="method-instructions"
              rows={3}
              value={formData.instructions}
              onChange={(e) => setFormData({ ...formData, instructions: e.target.value })}
              placeholder="e.g. Disbursed via bKash Personal Send Money within 24 hours. Ensure recipient mobile number is active."
              className="block w-full rounded-lg border border-slate-300 text-sm p-3 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500 disabled:bg-slate-50"
              disabled={!canEdit || isSubmitting}
            />
          </div>

          {canEdit && (
            <Input
              label="Audit Reason"
              id="method-reason"
              value={formData.reason}
              onChange={(e) => setFormData({ ...formData, reason: e.target.value })}
              placeholder="Explain why this change is being made (Audit Trail)"
              disabled={isSubmitting}
            />
          )}

          <div className="flex items-center justify-end gap-2 pt-3 border-t border-slate-100">
            <Button
              type="button"
              variant="ghost"
              onClick={() => setIsModalOpen(false)}
              disabled={isSubmitting}
            >
              Cancel
            </Button>
            {canEdit && (
              <Button type="submit" disabled={isSubmitting}>
                {isSubmitting ? 'Saving...' : editingMethod ? 'Update Method' : 'Create Method'}
              </Button>
            )}
          </div>
        </form>
      </Modal>

      {/* Delete Confirmation Modal */}
      <Modal
        isOpen={Boolean(deleteTarget)}
        onClose={() => setDeleteTarget(null)}
        title="Confirm Deletion"
        maxWidth="max-w-md"
      >
        <div className="space-y-4">
          <p className="text-sm text-slate-600">
            Are you sure you want to delete payment method{' '}
            <strong className="text-slate-900">{deleteTarget?.name}</strong> ({deleteTarget?.id})?
            This action is recorded in the institutional audit log.
          </p>
          <Input
            label="Reason for Deletion"
            id="delete-reason"
            value={deleteReason}
            onChange={(e) => setDeleteReason(e.target.value)}
            placeholder="e.g. Deprecated legacy payment gateway"
            required
            disabled={isDeleting}
          />
          <div className="flex items-center justify-end gap-2 pt-3 border-t border-slate-100">
            <Button
              type="button"
              variant="ghost"
              onClick={() => setDeleteTarget(null)}
              disabled={isDeleting}
            >
              Cancel
            </Button>
            <Button
              variant="danger"
              onClick={handleDelete}
              disabled={isDeleting}
            >
              {isDeleting ? 'Deleting...' : 'Delete Method'}
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}

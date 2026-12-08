import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  Wallet,
  XCircle,
  Clock,
  Search,
  RefreshCw,
  Eye,
  EyeOff,
  Copy,
  Check,
  AlertCircle,
  ArrowUpRight,
  ShieldAlert,
  ChevronLeft,
  ChevronRight,
  Send,
  Upload,
  Image as ImageIcon,
  CheckCircle2,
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
import { withdrawalsApi } from '../api/client';

const STATUS_TABS = [
  { key: 'ALL', label: 'All Payouts' },
  { key: 'REQUESTED', label: 'Pending Review' },
  { key: 'PAID', label: 'Paid (Completed)' },
  { key: 'REJECTED', label: 'Rejected' },
];

function PaymentMethodBadge({ method }) {
  const cleanMethod = (method || '').trim();
  const lower = cleanMethod.toLowerCase();

  let label = cleanMethod;
  let styleClass = 'bg-slate-100 text-slate-700 border-slate-300';

  if (!cleanMethod || lower === 'method unavailable' || lower === 'unknown' || lower === 'n/a') {
    return (
      <span className="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-medium bg-slate-100 text-slate-500 border border-slate-200">
        Method unavailable
      </span>
    );
  }

  if (lower === 'bkash') {
    label = 'bKash';
    styleClass = 'bg-pink-50 text-pink-700 border-pink-200 font-semibold';
  } else if (lower === 'nagad') {
    label = 'Nagad';
    styleClass = 'bg-orange-50 text-orange-700 border-orange-200 font-semibold';
  } else if (lower === 'rocket' || lower.includes('rocket')) {
    label = 'Rocket';
    styleClass = 'bg-purple-50 text-purple-700 border-purple-200 font-semibold';
  } else if (lower === 'upay' || lower.includes('upay')) {
    label = 'Upay';
    styleClass = 'bg-sky-50 text-sky-700 border-sky-200 font-semibold';
  } else if (lower === 'bank') {
    label = 'Bank';
    styleClass = 'bg-blue-50 text-blue-700 border-blue-200 font-semibold';
  } else if (lower === 'binance' || lower.includes('binance') || lower.includes('usdt')) {
    label = 'Binance';
    styleClass = 'bg-amber-50 text-amber-800 border-amber-300 font-semibold';
  } else if (lower === 'cellfin' || lower.includes('cellfin') || lower === 'ibbl') {
    label = 'Cellfin';
    styleClass = 'bg-emerald-50 text-emerald-700 border-emerald-200 font-semibold';
  }

  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded text-[11px] border ${styleClass}`}>
      {label}
    </span>
  );
}

function AccountRevealControl({ payoutCode, maskedAccount, variant = 'table' }) {
  const [revealed, setRevealed] = useState(false);
  const [fullAccount, setFullAccount] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [copied, setCopied] = useState(false);

  const handleToggleReveal = async () => {
    if (revealed) {
      setRevealed(false);
      setFullAccount(null);
      setError(null);
      setCopied(false);
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const res = await withdrawalsApi.revealAccount(payoutCode);
      if (res && res.ok && res.account_number) {
        setFullAccount(res.account_number);
        setRevealed(true);
      } else {
        setError(res?.message || res?.error || 'Super Admin authorization required');
      }
    } catch (err) {
      setError(err?.message || 'Failed to reveal account');
    } finally {
      setLoading(false);
    }
  };

  const handleCopy = async () => {
    if (!fullAccount) return;
    try {
      // Normalize raw account value: strip any 'UID:' / 'Uid:' prefix and surrounding whitespace
      const cleanValue = String(fullAccount).replace(/^(?:uid|account)\s*:\s*/i, '').trim();
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(cleanValue);
      } else {
        const textArea = document.createElement('textarea');
        textArea.value = cleanValue;
        textArea.style.position = 'fixed';
        textArea.style.left = '-999999px';
        document.body.appendChild(textArea);
        textArea.focus();
        textArea.select();
        document.execCommand('copy');
        textArea.remove();
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setError('Clipboard copy failed');
    }
  };

  const displayedText = revealed && fullAccount ? fullAccount : (maskedAccount || '—');

  return (
    <div className={`flex flex-col ${variant === 'detail' ? 'gap-1' : 'gap-0.5'}`}>
      <div className="inline-flex items-center gap-1.5 font-mono text-xs flex-wrap">
        <span
          className={`font-semibold tracking-wider transition-colors ${
            revealed
              ? 'text-emerald-700 bg-emerald-50 px-1.5 py-0.5 rounded border border-emerald-200'
              : 'text-slate-600'
          }`}
        >
          {displayedText}
        </span>

        {/* Reveal / Hide Toggle Button */}
        <button
          type="button"
          onClick={handleToggleReveal}
          disabled={loading}
          title={revealed ? 'Hide full account number' : 'Super Admin: Reveal full account number'}
          className="p-1 text-slate-400 hover:text-slate-700 hover:bg-slate-100 rounded transition-colors disabled:opacity-50"
          aria-label={revealed ? 'Hide full account number' : 'Reveal full account number'}
        >
          {loading ? (
            <RefreshCw className="w-3.5 h-3.5 animate-spin text-slate-500" />
          ) : revealed ? (
            <EyeOff className="w-3.5 h-3.5 text-emerald-600" />
          ) : (
            <Eye className="w-3.5 h-3.5" />
          )}
        </button>

        {/* Copy Button (Only available when revealed) */}
        {revealed && fullAccount && (
          <button
            type="button"
            onClick={handleCopy}
            title={copied ? 'Copied to clipboard!' : 'Copy full account number'}
            className={`inline-flex items-center gap-1 px-1.5 py-0.5 text-[11px] font-sans font-medium rounded transition-colors ${
              copied
                ? 'bg-emerald-600 text-white'
                : 'text-slate-700 bg-slate-100 hover:bg-slate-200 hover:text-slate-900 border border-slate-300'
            }`}
            aria-label="Copy full account number"
          >
            {copied ? (
              <>
                <Check className="w-3 h-3 text-white" />
                <span>Copied!</span>
              </>
            ) : (
              <>
                <Copy className="w-3 h-3" />
                <span>Copy</span>
              </>
            )}
          </button>
        )}
      </div>

      {/* Inline Error Notice */}
      {error && (
        <span className="text-[10px] text-rose-600 font-sans flex items-center gap-1">
          <AlertCircle className="w-2.5 h-2.5 flex-shrink-0" />
          {error}
        </span>
      )}
    </div>
  );
}

const METHOD_FILTERS = [
  { key: 'ALL', label: 'All Methods' },
  { key: 'bkash', label: 'bKash' },
  { key: 'nagad', label: 'Nagad' },
  { key: 'rocket', label: 'Rocket' },
  { key: 'upay', label: 'Upay' },
  { key: 'cellfin', label: 'CellFin' },
  { key: 'bank', label: 'Bank' },
  { key: 'binance', label: 'Binance' },
];

export function WithdrawalsPage() {
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [methodFilter, setMethodFilter] = useState('ALL');
  const [searchInput, setSearchInput] = useState('');
  const [searchTerm, setSearchTerm] = useState('');

  const [withdrawals, setWithdrawals] = useState([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [stats, setStats] = useState({
    total: 0,
    pending: 0,
    paid: 0,
    rejected: 0,
    disbursed_sum_bdt: 0,
  });
  const limit = 20;

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [actionSuccess, setActionSuccess] = useState(null);

  // Detail & Action Modal state
  const [selectedPayout, setSelectedPayout] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [reviewNote, setReviewNote] = useState('');
  const [paymentRef, setPaymentRef] = useState('');
  const [actionError, setActionError] = useState(null);

  // Optional Payment Screenshot state
  const [screenshotFile, setScreenshotFile] = useState(null);
  const [screenshotPreview, setScreenshotPreview] = useState(null);
  const [screenshotBase64, setScreenshotBase64] = useState(null);
  const [screenshotError, setScreenshotError] = useState(null);

  const handleRemoveScreenshot = () => {
    setScreenshotFile(null);
    setScreenshotPreview(null);
    setScreenshotBase64(null);
    setScreenshotError(null);
  };

  const handleScreenshotChange = (e) => {
    const file = e.target.files?.[0];
    setScreenshotError(null);
    if (!file) return;

    const validTypes = ['image/jpeg', 'image/png', 'image/webp', 'image/jpg'];
    if (!validTypes.includes(file.type.toLowerCase())) {
      setScreenshotError('Unsupported image format. Allowed: JPG, PNG, WEBP.');
      return;
    }

    const maxSize = 5 * 1024 * 1024;
    if (file.size > maxSize) {
      setScreenshotError(`File size (${(file.size / (1024 * 1024)).toFixed(2)} MB) exceeds 5 MB limit.`);
      return;
    }

    setScreenshotFile(file);
    const reader = new FileReader();
    reader.onload = (loadEvt) => {
      const dataUrl = loadEvt.target.result;
      setScreenshotPreview(dataUrl);
      setScreenshotBase64(dataUrl);
    };
    reader.onerror = () => {
      setScreenshotError('Failed to read selected image.');
    };
    reader.readAsDataURL(file);
  };

  const requestIdRef = useRef(0);
  const abortControllerRef = useRef(null);

  const fetchWithdrawals = useCallback(async () => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
    const controller = new AbortController();
    abortControllerRef.current = controller;
    const reqId = ++requestIdRef.current;

    setLoading(true);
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
            withdrawalsApi.list({
              status: statusFilter,
              search: searchTerm,
              limit,
              offset,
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
        const rawList = Array.isArray(res.withdrawals) ? res.withdrawals : [];
        const seenCodes = new Set();
        const uniqueList = [];
        for (const w of rawList) {
          const code = w.payout_code || w.id;
          if (!code || !seenCodes.has(code)) {
            if (code) seenCodes.add(code);
            uniqueList.push(w);
          }
        }
        setWithdrawals(uniqueList);
        const resolvedTotal = typeof res.total === 'number' ? res.total : 0;
        setTotal(resolvedTotal);

        if (res.stats) {
          setStats(res.stats);
        } else {
          setStats({
            total: resolvedTotal,
            pending: uniqueList.filter((w) => ['REQUESTED', 'UNDER_REVIEW', 'APPROVED', 'PROCESSING', 'PENDING'].includes(w.status)).length,
            paid: uniqueList.filter((w) => w.status === 'PAID').length,
            rejected: uniqueList.filter((w) => w.status === 'REJECTED').length,
            disbursed_sum_bdt: uniqueList
              .filter((w) => w.status === 'PAID')
              .reduce((acc, cur) => acc + (Number(cur.amount_bdt) || 0), 0),
          });
        }
      } else {
        setError(res.message || 'Failed to retrieve withdrawals.');
      }
    } catch (err) {
      if (err?.name === 'AbortError' || controller.signal.aborted || reqId !== requestIdRef.current) {
        return;
      }
      setError(err?.message || 'Error querying withdrawals from database.');
    } finally {
      if (reqId === requestIdRef.current) {
        setLoading(false);
      }
    }
  }, [statusFilter, searchTerm, offset]);

  useEffect(() => {
    fetchWithdrawals();
    const onFocusOrVisible = () => {
      if (document.visibilityState === 'visible') {
        fetchWithdrawals();
      }
    };
    window.addEventListener('focus', onFocusOrVisible);
    document.addEventListener('visibilitychange', onFocusOrVisible);
    const intervalId = setInterval(() => {
      if (document.visibilityState === 'visible') {
        fetchWithdrawals();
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
  }, [fetchWithdrawals]);

  const handleSearchSubmit = (e) => {
    e.preventDefault();
    setOffset(0);
    setSearchTerm(searchInput.trim());
  };

  const handleOpenDetail = async (payoutCode) => {
    setSelectedPayout(null);
    setActionError(null);
    setReviewNote('');
    setPaymentRef('');
    handleRemoveScreenshot();
    try {
      const res = await withdrawalsApi.get(payoutCode);
      if (res.ok && res.withdrawal) {
        setSelectedPayout(res.withdrawal);
      } else {
        setError(res.message || 'Failed to load withdrawal detail.');
      }
    } catch (err) {
      setError(err?.message || 'Error loading withdrawal detail.');
    }
  };

  const handleReject = async () => {
    if (!selectedPayout) return;
    if (!reviewNote.trim()) {
      setActionError('A rejection reason note is required to explain why funds are refunded.');
      return;
    }

    setSubmitting(true);
    setActionError(null);
    try {
      const res = await withdrawalsApi.reject(selectedPayout.payout_code, {
        review_note: reviewNote.trim(),
      });

      if (res.ok) {
        setActionSuccess(`Payout ${selectedPayout.payout_code} rejected. Reserved funds refunded to user vault.`);
        setSelectedPayout(null);
        fetchWithdrawals();
      } else {
        setActionError(res.message || 'Failed to reject withdrawal.');
      }
    } catch (err) {
      setActionError(err?.message || 'Error rejecting withdrawal.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleMarkPaid = async () => {
    if (!selectedPayout) return;
    if (!paymentRef.trim()) {
      setActionError('MFS Transaction ID / Reference (e.g. TrxID) is required to mark as paid.');
      return;
    }

    setSubmitting(true);
    setActionError(null);
    try {
      const payload = {
        payment_reference: paymentRef.trim(),
        review_note: reviewNote.trim(),
      };
      if (screenshotBase64) {
        payload.screenshot_base64 = screenshotBase64;
        payload.screenshot_filename = screenshotFile?.name || 'payment_proof.jpg';
        payload.screenshot_content_type = screenshotFile?.type || 'image/jpeg';
      }

      const res = await withdrawalsApi.markPaid(selectedPayout.payout_code, payload);

      if (res.ok) {
        let successMsg = `Payout ${selectedPayout.payout_code} marked as PAID.`;
        if (paymentRef.trim()) {
          successMsg += ` Reference: ${paymentRef.trim()}.`;
        }
        if (screenshotBase64) {
          successMsg += ` (Screenshot attached to Telegram notification)`;
        }
        setActionSuccess(successMsg);
        setSelectedPayout(null);
        handleRemoveScreenshot();
        fetchWithdrawals();
      } else {
        setActionError(res.message || 'Failed to mark withdrawal as paid.');
      }
    } catch (err) {
      setActionError(err?.message || 'Error confirming disbursement.');
    } finally {
      setSubmitting(false);
    }
  };

  const getStatusBadge = (status) => {
    switch (status) {
      case 'PAID':
        return <Badge variant="success" dot>Paid</Badge>;
      case 'REQUESTED':
      case 'UNDER_REVIEW':
      case 'APPROVED':
      case 'PROCESSING':
      case 'PENDING':
        return <Badge variant="warning" dot>Pending Review</Badge>;
      case 'REJECTED':
        return <Badge variant="danger" dot>Rejected</Badge>;
      default:
        return <Badge variant="neutral">{status}</Badge>;
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight">Withdrawal Requests</h2>
          <p className="text-xs text-slate-500 mt-1">
            Strict FIFO queue ordering, atomic double-entry balance releases, and MFS disbursement tracking.
          </p>
        </div>
        <Button size="sm" variant="outline" onClick={fetchWithdrawals} disabled={loading}>
          <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </Button>
      </div>

      {actionSuccess && (
        <AlertBanner
          variant="success"
          title="Withdrawal Updated"
          message={actionSuccess}
          onDismiss={() => setActionSuccess(null)}
        />
      )}

      {error && (
        <AlertBanner
          variant="error"
          title="Withdrawals Query Notice"
          message={error}
          onDismiss={() => setError(null)}
        />
      )}

      {/* Scannable Metric Summary Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <SummaryCard
          title="Total Withdrawals"
          value={total.toLocaleString()}
          subtext={
            statusFilter !== 'ALL'
              ? `Filtered by ${statusFilter}`
              : 'All user disbursement requests'
          }
          icon={Wallet}
          color="text-brand-600"
          bg="bg-brand-50"
          onClick={() => { setStatusFilter('ALL'); setOffset(0); }}
          active={statusFilter === 'ALL'}
        />
        <SummaryCard
          title="Pending Review (FIFO)"
          value={stats.pending || 0}
          subtext={stats.pending > 0 ? 'Awaiting administrative disbursal' : 'Queue fully processed'}
          icon={Clock}
          color="text-amber-600"
          bg="bg-amber-50"
          badgeText={stats.pending > 0 ? 'Needs Action' : undefined}
          onClick={() => { setStatusFilter('REQUESTED'); setOffset(0); }}
          active={statusFilter === 'REQUESTED'}
        />
        <SummaryCard
          title="Total Disbursed"
          value={`৳${(stats.disbursed_sum_bdt || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`}
          subtext={`${stats.paid || 0} completed payouts via MFS/Bank`}
          icon={CheckCircle2}
          color="text-emerald-600"
          bg="bg-emerald-50"
          onClick={() => { setStatusFilter('PAID'); setOffset(0); }}
          active={statusFilter === 'PAID'}
        />
        <SummaryCard
          title="Rejected / Voided"
          value={stats.rejected || 0}
          subtext="Returned to user balance"
          icon={RotateCcw}
          color="text-rose-600"
          bg="bg-rose-50"
          onClick={() => { setStatusFilter('REJECTED'); setOffset(0); }}
          active={statusFilter === 'REJECTED'}
        />
      </div>

      <Card>
        {/* Filters and Search Bar */}
        <div className="p-4 border-b border-slate-100 flex flex-col gap-3">
          <div className="flex flex-col md:flex-row gap-3 items-center justify-between">
            <div className="flex flex-wrap gap-1 bg-slate-100 p-1 rounded-lg w-full md:w-auto">
              {STATUS_TABS.map((tab) => (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => {
                    setOffset(0);
                    setStatusFilter(tab.key);
                  }}
                  className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors ${
                    statusFilter === tab.key
                      ? 'bg-white text-slate-900 shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <form onSubmit={handleSearchSubmit} className="w-full md:w-80 flex gap-2 relative">
              <div className="relative flex-1">
                <Input
                  icon={Search}
                  placeholder="Payout code, User ID, or Phone..."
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
                Filter
              </Button>
            </form>
          </div>

          {/* Payment Method Quick Filter Pills */}
          <div className="flex flex-wrap items-center gap-1.5">
            {METHOD_FILTERS.map((mf) => (
              <button
                key={mf.key}
                type="button"
                onClick={() => setMethodFilter(mf.key)}
                className={`px-2.5 py-1 text-[11px] font-semibold rounded-md border transition-colors ${
                  methodFilter === mf.key
                    ? 'bg-slate-900 text-white border-slate-900'
                    : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-50 hover:text-slate-900'
                }`}
              >
                {mf.label}
              </button>
            ))}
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
              methodFilter !== 'ALL' && {
                label: 'Method',
                value: METHOD_FILTERS.find((m) => m.key === methodFilter)?.label || methodFilter,
                onClear: () => setMethodFilter('ALL'),
                active: true,
              },
              searchTerm && {
                label: 'Search',
                value: `"${searchTerm}"`,
                onClear: () => { setSearchTerm(''); setSearchInput(''); setOffset(0); },
                active: true,
              },
            ].filter(Boolean)}
            onReset={() => {
              setStatusFilter('ALL');
              setMethodFilter('ALL');
              setSearchInput('');
              setSearchTerm('');
              setOffset(0);
            }}
          />
        </div>

        {/* Withdrawals Table */}
        {(() => {
          const displayedWithdrawals = !Array.isArray(withdrawals)
            ? []
            : methodFilter === 'ALL'
              ? withdrawals
              : withdrawals.filter((w) => {
                  const m = String(w.payment_method || w.method || '').toLowerCase();
                  if (methodFilter === 'cellfin') return m.includes('cellfin') || m.includes('ibbl');
                  if (methodFilter === 'binance') return m.includes('binance') || m.includes('usdt');
                  if (methodFilter === 'bank') return m.includes('bank') && !m.includes('cellfin');
                  return m.includes(methodFilter);
                });
          if (loading) {
            return (
              <div className="py-16 flex justify-center">
                <LoadingSpinner size="lg" text="Retrieving payout requests from database..." />
              </div>
            );
          }
          if (displayedWithdrawals.length === 0) {
            return (
              <EmptyState
                title="No withdrawals found"
                description={searchTerm ? `No withdrawals matched "${searchTerm}".` : 'No payout requests in this queue.'}
                actionLabel="Reset Filters"
                onAction={() => {
                  setStatusFilter('ALL');
                  setMethodFilter('ALL');
                  setSearchInput('');
                  setSearchTerm('');
                  setOffset(0);
                }}
              />
            );
          }
          return (
          <>
            <Table>
              <TableHead>
                <tr>
                  <TableCell isHeader>FIFO Queue</TableCell>
                  <TableCell isHeader>Payout Code</TableCell>
                  <TableCell isHeader>User</TableCell>
                  <TableCell isHeader>Payment Method & Account</TableCell>
                  <TableCell isHeader>Amount (BDT)</TableCell>
                  <TableCell isHeader>Status</TableCell>
                  <TableCell isHeader>Requested At</TableCell>
                  <TableCell isHeader className="text-right">Actions</TableCell>
                </tr>
              </TableHead>
              <TableBody>
                {displayedWithdrawals.map((w, index) => {
                  const amtBdt = ((w.amount_minor || 0) / 100);
                  const isPending = ['REQUESTED', 'UNDER_REVIEW', 'APPROVED', 'PROCESSING', 'PENDING'].includes(w.status);
                  return (
                    <TableRow key={w.payout_code || w.id || `wth-${index}`}>
                      <TableCell>
                        {isPending ? (
                          <span className="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-bold bg-amber-100 text-amber-800">
                            #{offset + index + 1}
                          </span>
                        ) : (
                          <span className="text-xs text-slate-400">—</span>
                        )}
                      </TableCell>
                      <TableCell className="font-mono font-medium text-slate-900">
                        {w.payout_code}
                      </TableCell>
                      <TableCell className="text-xs">
                        <div className="font-semibold text-slate-900 leading-tight">
                          {w.user_name || w.display_name || (w.username ? `@${w.username.replace(/^@/, '')}` : null) || `User ${w.user_id || w.telegram_id}`}
                        </div>
                        <div className="font-mono text-[11px] text-slate-500 flex items-center gap-1 mt-0.5">
                          <span>ID: {w.user_id || w.telegram_id}</span>
                          {w.username && (
                            <span className="text-brand-600">(@{w.username.replace(/^@/, '')})</span>
                          )}
                        </div>
                      </TableCell>
                      <TableCell>
                        <div className="space-y-1">
                          <div>
                            <PaymentMethodBadge method={w.payment_method || w.method} />
                          </div>
                          <AccountRevealControl
                            payoutCode={w.payout_code}
                            maskedAccount={w.account_number_masked || w.account_number || w.recipient_wallet}
                            variant="table"
                          />
                        </div>
                      </TableCell>
                      <TableCell className="font-bold text-slate-900">
                        ৳{amtBdt.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                      </TableCell>
                      <TableCell>
                        <div className="flex flex-col gap-1 items-start">
                          {getStatusBadge(w.status)}
                          {(w.has_proof_screenshot || w.proof_screenshot_base64 || w.screenshot_base64 || w.proof_screenshot_url) && (
                            <span className="inline-flex items-center text-[10px] text-emerald-700 bg-emerald-50 px-1.5 py-0.5 rounded font-medium">
                              🧾 Screenshot Proof
                            </span>
                          )}
                        </div>
                      </TableCell>
                      <TableCell className="text-xs text-slate-500">
                        {w.created_at ? w.created_at.replace('T', ' ').substring(0, 16) : 'N/A'}
                      </TableCell>
                      <TableCell className="text-right">
                        <Button
                          size="sm"
                          variant="ghost"
                          className="text-brand-600 hover:text-brand-700 hover:bg-brand-50 font-semibold"
                          onClick={() => handleOpenDetail(w.payout_code)}
                        >
                          <Eye className="w-3.5 h-3.5 mr-1" />
                          Process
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
                <span className="font-semibold text-slate-800">{total}</span> payout requests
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
          );
        })()}
      </Card>

      {/* Payout Detail & Processing Modal */}
      {selectedPayout && (
        <Modal
          isOpen={true}
          onClose={() => setSelectedPayout(null)}
          title={`Process Withdrawal: ${selectedPayout.payout_code}`}
          maxWidth="max-w-lg"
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

            {/* Payout Metadata Grid */}
            <div className="grid grid-cols-2 gap-3 text-xs bg-slate-50 p-3.5 rounded-xl border border-slate-200">
              <div>
                <span className="text-slate-400 block mb-0.5">User / Telegram ID</span>
                <div className="font-semibold text-slate-900 leading-tight">
                  {selectedPayout.user_name || selectedPayout.display_name || (selectedPayout.username ? `@${selectedPayout.username.replace(/^@/, '')}` : null) || `User ${selectedPayout.user_id || selectedPayout.telegram_id}`}
                </div>
                <div className="font-mono text-[11px] text-slate-500 mt-0.5">
                  ID: {selectedPayout.user_id || selectedPayout.telegram_id}
                  {selectedPayout.username && ` (@${selectedPayout.username.replace(/^@/, '')})`}
                </div>
              </div>
              <div>
                <span className="text-slate-400 block">Current Status</span>
                <div>{getStatusBadge(selectedPayout.status)}</div>
              </div>
              <div>
                <span className="text-slate-400 block mb-1">Payment Method</span>
                <PaymentMethodBadge method={selectedPayout.payment_method || selectedPayout.method} />
              </div>
              <div>
                <span className="text-slate-400 block mb-1">Destination Account</span>
                <AccountRevealControl
                  payoutCode={selectedPayout.payout_code}
                  maskedAccount={selectedPayout.account_number_masked || selectedPayout.account_number || selectedPayout.recipient_wallet}
                  variant="detail"
                />
              </div>
              <div>
                <span className="text-slate-400 block">Payout Amount</span>
                <span className="font-bold text-base text-slate-900">
                  ৳{((selectedPayout.amount_minor || 0) / 100).toFixed(2)} BDT
                </span>
              </div>
              <div>
                <span className="text-slate-400 block">Requested At</span>
                <span className="text-slate-600">{selectedPayout.created_at || 'N/A'}</span>
              </div>
            </div>

            {/* Status-specific action controls */}
            {['REQUESTED', 'UNDER_REVIEW', 'APPROVED', 'PROCESSING', 'PENDING'].includes(selectedPayout.status) ? (
              <div className="space-y-3 pt-2 border-t border-slate-100">
                <div className="p-2.5 bg-brand-50 border border-brand-200 rounded-xl text-xs text-brand-900">
                  <strong>Review & Process Disbursement:</strong> Disburse ৳{((selectedPayout.amount_minor || 0) / 100).toFixed(2)} BDT via{' '}
                  <strong className="underline decoration-brand-300">
                    {selectedPayout.payment_method || selectedPayout.method || 'the verified method'}
                  </strong>{' '}
                  to the destination account above (use Reveal to view the full unmasked number), then enter the transaction ID below to mark as Paid, or provide a note to Reject & Refund.
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    MFS Transaction ID / Reference (Mandatory for Paid)
                  </label>
                  <Input
                    placeholder="e.g. TrxID 9K28A1M84"
                    value={paymentRef}
                    onChange={(e) => setPaymentRef(e.target.value)}
                    disabled={submitting}
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    Administrative / Completion Note (Mandatory if rejecting)
                  </label>
                  <Input
                    placeholder="Mandatory if rejecting, optional if marking paid..."
                    value={reviewNote}
                    onChange={(e) => setReviewNote(e.target.value)}
                    disabled={submitting}
                  />
                </div>

                {/* Payment Proof / Screenshot Upload Section */}
                <div className="space-y-1.5 pt-1">
                  <label className="block text-xs font-semibold text-slate-700">
                    Payment Proof / Screenshot (Optional)
                  </label>
                  <p className="text-[11px] text-slate-500">
                    JPG, PNG or WEBP (Max 5 MB). Sent directly as a Telegram photo confirmation with caption to the user.
                  </p>

                  {screenshotError && (
                    <p className="text-xs text-rose-600 bg-rose-50 border border-rose-200 rounded-lg p-2">
                      {screenshotError}
                    </p>
                  )}

                  {!screenshotPreview ? (
                    <label className="flex flex-col items-center justify-center border-2 border-dashed border-slate-300 hover:border-brand-400 bg-slate-50/50 hover:bg-slate-50 rounded-xl p-4 cursor-pointer transition-colors group">
                      <Upload className="w-5 h-5 text-slate-400 group-hover:text-brand-600 mb-1" />
                      <span className="text-xs font-medium text-slate-700 group-hover:text-brand-700">
                        Select payment screenshot
                      </span>
                      <span className="text-[10px] text-slate-400 mt-0.5">
                        Click to browse image file
                      </span>
                      <input
                        type="file"
                        accept="image/jpeg,image/png,image/webp"
                        className="hidden"
                        onChange={handleScreenshotChange}
                      />
                    </label>
                  ) : (
                    <div className="relative border border-slate-200 rounded-xl p-2.5 bg-white flex items-center gap-3">
                      <img
                        src={screenshotPreview}
                        alt="Payment proof preview"
                        className="w-16 h-16 object-cover rounded-lg border border-slate-200 shadow-sm"
                      />
                      <div className="flex-1 min-w-0">
                        <p className="text-xs font-medium text-slate-800 truncate">
                          {screenshotFile?.name || 'Selected screenshot'}
                        </p>
                        <p className="text-[10px] text-slate-400 mt-0.5">
                          {screenshotFile?.size ? `${(screenshotFile.size / 1024).toFixed(1)} KB` : 'Ready to attach'}
                        </p>
                        <span className="inline-flex items-center text-[10px] font-semibold text-emerald-700 bg-emerald-50 px-1.5 py-0.5 rounded mt-1">
                          Attached for Telegram delivery
                        </span>
                      </div>
                      <div className="flex flex-col gap-1">
                        <label className="cursor-pointer text-[11px] font-medium text-brand-600 hover:text-brand-800 p-1">
                          Replace
                          <input
                            type="file"
                            accept="image/jpeg,image/png,image/webp"
                            className="hidden"
                            onChange={handleScreenshotChange}
                          />
                        </label>
                        <button
                          type="button"
                          onClick={handleRemoveScreenshot}
                          className="text-[11px] font-medium text-rose-600 hover:text-rose-800 p-1"
                        >
                          Remove
                        </button>
                      </div>
                    </div>
                  )}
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
                    Reject & Refund
                  </Button>
                  <Button
                    size="sm"
                    variant="success"
                    onClick={handleMarkPaid}
                    disabled={submitting || !paymentRef.trim()}
                  >
                    <Send className="w-3.5 h-3.5 mr-1.5" />
                    {submitting ? 'Confirming...' : 'Mark as PAID'}
                  </Button>
                </div>
              </div>
            ) : (
              <div className="p-3 bg-slate-50 rounded-xl text-xs text-slate-600 space-y-2">
                <span className="font-semibold block text-slate-700">Disbursement Record:</span>
                <div>Status: <strong>{selectedPayout.status}</strong></div>
                <div>Payment Method: <strong className="font-medium text-slate-900">{selectedPayout.payment_method || selectedPayout.method || 'Method unavailable'}</strong></div>
                {selectedPayout.payment_reference && (
                  <div>Transaction Reference: <strong className="font-mono text-slate-900">{selectedPayout.payment_reference}</strong></div>
                )}
                {selectedPayout.review_note && (
                  <div>Note: <em>"{selectedPayout.review_note}"</em></div>
                )}
                {selectedPayout.reviewed_by && (
                  <div>Processed by: <span className="font-mono">{selectedPayout.reviewed_by}</span></div>
                )}
                {(selectedPayout.proof_screenshot_base64 || selectedPayout.screenshot_base64 || selectedPayout.payment_proof_base64 || selectedPayout.proof_screenshot_url) && (
                  <div className="pt-2 border-t border-slate-200 mt-2">
                    <span className="font-semibold block text-slate-700 mb-1.5 flex items-center gap-1.5">
                      <ImageIcon className="w-4 h-4 text-emerald-600" />
                      Payment Receipt Screenshot (Delivered to User via Telegram):
                    </span>
                    <a
                      href={selectedPayout.proof_screenshot_base64 || selectedPayout.screenshot_base64 || selectedPayout.payment_proof_base64 || selectedPayout.proof_screenshot_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-block relative group rounded-lg overflow-hidden border border-slate-300 shadow-sm hover:border-brand-500 transition-colors bg-white p-1"
                    >
                      <img
                        src={selectedPayout.proof_screenshot_base64 || selectedPayout.screenshot_base64 || selectedPayout.payment_proof_base64 || selectedPayout.proof_screenshot_url}
                        alt="Payment receipt proof"
                        className="max-h-48 rounded-md object-contain bg-slate-50"
                      />
                      <span className="block text-[10px] text-slate-500 group-hover:text-brand-600 mt-1">
                        Click to view full screenshot in new tab
                      </span>
                    </a>
                  </div>
                )}
              </div>
            )}
          </div>
        </Modal>
      )}
    </div>
  );
}

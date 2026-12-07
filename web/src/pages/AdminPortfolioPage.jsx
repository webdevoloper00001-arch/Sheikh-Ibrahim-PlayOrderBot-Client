import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Briefcase,
  Download,
  RefreshCw,
  Calendar,
  TrendingUp,
  Wallet,
  Clock,
  CheckCircle2,
  RotateCcw,
  Layers,
  CreditCard,
  BarChart3,
  FileText,
} from 'lucide-react';
import { Card, CardHeader, CardBody } from '../components/common/Card';
import { Table, TableHead, TableBody, TableRow, TableCell } from '../components/common/Table';
import { Badge } from '../components/common/Badge';
import { Button } from '../components/common/Button';
import { AlertBanner } from '../components/common/AlertBanner';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { apiClient, getSessionToken, resolveApiUrl, API_BASE_URL } from '../api/client';

const PERIOD_OPTIONS = [
  { key: 'today', label: 'Today' },
  { key: '7d', label: '7 Days' },
  { key: 'this_month', label: 'This Month' },
  { key: 'monthly', label: 'Monthly' },
  { key: 'custom', label: 'Custom Date Range' },
];

function getMethodBadgeClasses(key = '') {
  const k = String(key).toLowerCase();
  if (k.includes('bkash')) return { pill: 'bg-pink-50 text-pink-700 border-pink-200', bar: 'bg-pink-500' };
  if (k.includes('nagad')) return { pill: 'bg-orange-50 text-orange-700 border-orange-200', bar: 'bg-orange-500' };
  if (k.includes('rocket')) return { pill: 'bg-purple-50 text-purple-700 border-purple-200', bar: 'bg-purple-500' };
  if (k.includes('upay')) return { pill: 'bg-sky-50 text-sky-700 border-sky-200', bar: 'bg-sky-500' };
  if (k.includes('cellfin') || k.includes('ibbl')) return { pill: 'bg-emerald-50 text-emerald-700 border-emerald-200', bar: 'bg-emerald-500' };
  if (k.includes('binance') || k.includes('usdt')) return { pill: 'bg-amber-50 text-amber-800 border-amber-300', bar: 'bg-amber-500' };
  if (k.includes('bank')) return { pill: 'bg-blue-50 text-blue-700 border-blue-200', bar: 'bg-blue-500' };
  return { pill: 'bg-slate-100 text-slate-700 border-slate-200', bar: 'bg-slate-500' };
}

function escapeCsvCell(val) {
  const s = String(val ?? '');
  if (s.includes(',') || s.includes('"') || s.includes('\n')) {
    return `"${s.replace(/"/g, '""')}"`;
  }
  return s;
}

export function AdminPortfolioPage() {
  const todayIso = useMemo(() => new Date().toISOString().slice(0, 10), []);
  const firstOfMonthIso = useMemo(() => `${todayIso.slice(0, 8)}01`, [todayIso]);

  const [period, setPeriod] = useState('this_month');
  const [customStart, setCustomStart] = useState(firstOfMonthIso);
  const [customEnd, setCustomEnd] = useState(todayIso);
  const [appliedRange, setAppliedRange] = useState({ start: firstOfMonthIso, end: todayIso });
  const [seriesView, setSeriesView] = useState('daily'); // 'daily' | 'monthly'

  const [portfolio, setPortfolio] = useState(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isExportingPdf, setIsExportingPdf] = useState(false);
  const [error, setError] = useState(null);

  const fetchPortfolio = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams();
      params.set('period', period);
      if (period === 'custom') {
        if (appliedRange.start) params.set('start_date', appliedRange.start);
        if (appliedRange.end) params.set('end_date', appliedRange.end);
      }
      const res = await apiClient(`/api/admin/portfolio?${params.toString()}`);
      if (res && (res.ok || res.success)) {
        setPortfolio(res);
      } else {
        setError(res?.message || 'Failed to load Admin Portfolio analytics.');
      }
    } catch (err) {
      setError(err?.message || 'Unable to connect to Admin Portfolio endpoint.');
    } finally {
      setIsLoading(false);
    }
  }, [period, appliedRange]);

  useEffect(() => {
    fetchPortfolio();
  }, [fetchPortfolio]);

  const handleSelectPeriod = (nextPeriod) => {
    setPeriod(nextPeriod);
    if (nextPeriod === 'monthly') {
      setSeriesView('monthly');
    } else if (seriesView === 'monthly' && nextPeriod !== 'custom') {
      setSeriesView('daily');
    }
  };

  const handleApplyCustomRange = (e) => {
    e.preventDefault();
    setAppliedRange({ start: customStart, end: customEnd });
  };

  const summary = portfolio?.summary || {};
  const methods = Array.isArray(portfolio?.method_breakdown) ? portfolio.method_breakdown : [];
  const dailyRows = useMemo(() => {
    const rows = Array.isArray(portfolio?.daily_rows) ? portfolio.daily_rows : [];
    return [...rows].reverse();
  }, [portfolio]);
  const monthlyRows = useMemo(() => {
    const rows = Array.isArray(portfolio?.monthly_rows) ? portfolio.monthly_rows : [];
    return [...rows].reverse();
  }, [portfolio]);

  const activeSeriesRows = seriesView === 'monthly' ? monthlyRows : dailyRows;

  // Independent max scales so USD ($X.XX) and BDT (৳X.XX) bars each render proportionally
  const { maxUsdCents, maxPaidPaisa } = useMemo(() => {
    let maxU = 100; // min $1.00 scale
    let maxB = 100; // min ৳1.00 scale
    for (const r of activeSeriesRows) {
      maxU = Math.max(maxU, Number(r.net_usd_cents || 0));
      maxB = Math.max(maxB, Number(r.paid_paisa || 0));
    }
    return { maxUsdCents: maxU, maxPaidPaisa: maxB };
  }, [activeSeriesRows]);

  const handleExportCsv = () => {
    if (!portfolio) return;
    const lines = [];
    const pushRow = (arr) => lines.push(arr.map(escapeCsvCell).join(','));

    pushRow(['Admin Portfolio Statement']);
    pushRow(['Period', portfolio.period_label || period]);
    pushRow(['Generated At (BST)', portfolio.generated_at || '']);
    lines.push('');

    pushRow(['Order Listed Volume KPIs (USD)']);
    pushRow(['Metric', 'Count', 'Listed Volume (USD)', 'USD Cents']);
    pushRow(['Active GPC Listed Volume', summary.gpc_count ?? 0, `$${summary.gpc_usd ?? '0.00'}`, summary.gpc_usd_cents ?? 0]);
    pushRow(['Active Coupon Listed Volume', summary.coupon_count ?? 0, `$${summary.coupon_usd ?? '0.00'}`, summary.coupon_usd_cents ?? 0]);
    pushRow(['Combined Net Listed Volume', summary.total_items_count ?? 0, `$${summary.total_usd ?? '0.00'}`, summary.total_usd_cents ?? 0]);
    pushRow(['Reversed / Refunded Listed Volume', summary.total_refunded_count ?? 0, `$${summary.total_refunded_usd ?? '0.00'}`, summary.total_refunded_usd_cents ?? 0]);
    lines.push('');

    pushRow(['Payout & Balance Standing KPIs (BDT)']);
    pushRow(['Metric', 'Count', 'Amount (BDT)', 'Amount (Paisa)']);
    pushRow(['Total Paid / Disbursed (Period)', summary.paid_count ?? 0, summary.paid_bdt ?? '0.00', summary.paid_paisa ?? 0]);
    pushRow(['All-Time Paid / Disbursed', summary.lifetime_paid_count ?? 0, summary.lifetime_paid_bdt ?? '0.00', summary.lifetime_paid_paisa ?? 0]);
    pushRow(['Live Pending Payout Obligations', summary.pending_payout_count ?? 0, summary.pending_payout_bdt ?? '0.00', summary.pending_payout_paisa ?? 0]);
    pushRow(['Available User Wallet Balances', '-', summary.available_user_balance_bdt ?? '0.00', summary.available_user_balance_paisa ?? 0]);
    pushRow(['Net Balance Standing', '-', summary.net_standing_bdt ?? '0.00', summary.net_standing_paisa ?? 0]);
    lines.push('');

    pushRow(['Payment Method Breakdown (BDT)']);
    pushRow(['Method', 'Paid Count', 'Paid (BDT)', 'Pending Count', 'Pending (BDT)', 'Total (BDT)', 'Paid Share (%)']);
    methods.forEach((m) => {
      pushRow([
        m.method,
        m.paid_count ?? 0,
        m.paid_bdt ?? '0.00',
        m.pending_count ?? 0,
        m.pending_bdt ?? '0.00',
        m.total_bdt ?? '0.00',
        `${m.share_pct ?? 0}%`,
      ]);
    });
    lines.push('');

    pushRow(['Month-by-Month Breakdown']);
    pushRow(['Month', 'GPC Count', 'GPC Listed (USD)', 'Coupon Count', 'Coupon Listed (USD)', 'Reversed Count', 'Reversed (USD)', 'Net Listed (USD)', 'Paid Count', 'Paid (BDT)', 'Pending (BDT)']);
    monthlyRows.forEach((r) => {
      pushRow([
        r.label,
        r.gpc_count ?? 0,
        `$${r.gpc_usd ?? '0.00'}`,
        r.coupon_count ?? 0,
        `$${r.coupon_usd ?? '0.00'}`,
        r.refunded_count ?? 0,
        `$${r.refunded_usd ?? '0.00'}`,
        `$${r.net_usd ?? '0.00'}`,
        r.paid_count ?? 0,
        r.paid_bdt ?? '0.00',
        r.pending_bdt ?? '0.00',
      ]);
    });
    lines.push('');

    pushRow(['Day-by-Day Breakdown']);
    pushRow(['Date', 'GPC Count', 'GPC Listed (USD)', 'Coupon Count', 'Coupon Listed (USD)', 'Reversed Count', 'Reversed (USD)', 'Net Listed (USD)', 'Paid Count', 'Paid (BDT)', 'Pending (BDT)']);
    dailyRows.forEach((r) => {
      pushRow([
        r.date,
        r.gpc_count ?? 0,
        `$${r.gpc_usd ?? '0.00'}`,
        r.coupon_count ?? 0,
        `$${r.coupon_usd ?? '0.00'}`,
        r.refunded_count ?? 0,
        `$${r.refunded_usd ?? '0.00'}`,
        `$${r.net_usd ?? '0.00'}`,
        r.paid_count ?? 0,
        r.paid_bdt ?? '0.00',
        r.pending_bdt ?? '0.00',
      ]);
    });

    const csvContent = lines.join('\r\n');
    const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' });
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `Admin_Portfolio_${period}_${todayIso}.csv`;
    document.body.appendChild(a);
    a.click();
    window.URL.revokeObjectURL(url);
    document.body.removeChild(a);
  };

  const handleExportPdf = async () => {
    try {
      setIsExportingPdf(true);
      setError(null);
      const params = new URLSearchParams();
      params.set('period', period);
      params.set('view', seriesView);
      if (period === 'custom') {
        if (appliedRange.start) params.set('start_date', appliedRange.start);
        if (appliedRange.end) params.set('end_date', appliedRange.end);
      }
      const token = getSessionToken();
      const res = await fetch(resolveApiUrl(`/api/admin/portfolio/export-pdf?${params.toString()}`), {
        credentials: API_BASE_URL ? 'omit' : 'same-origin',
        headers: {
          ...(token ? { Authorization: `Bearer ${token}`, 'x-admin-token': token } : {}),
        },
      });
      if (!res.ok) {
        throw new Error(`PDF export failed with HTTP ${res.status}`);
      }
      const blob = await res.blob();
      const downloadUrl = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = downloadUrl;
      a.download = `Admin_Portfolio_${period}_${todayIso}.pdf`;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(downloadUrl);
      document.body.removeChild(a);
    } catch (err) {
      setError(err?.message || 'Failed to generate Admin Portfolio PDF report.');
    } finally {
      setIsExportingPdf(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            <Briefcase className="w-5 h-5 text-brand-600" />
            Admin Portfolio
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            {portfolio?.period_label
              ? `${portfolio.period_label} • GPC & Coupon USD listed price volume and BDT payouts (Asia/Dhaka UTC+6, orders from Dec 2, 2026 2:00 PM BST onward).`
              : 'GPC & Coupon USD listed price volume, disbursed BDT by payment method, pending obligations, and time-series portfolio standing.'}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="outline"
            icon={FileText}
            onClick={handleExportPdf}
            disabled={isLoading || isExportingPdf || !portfolio}
          >
            {isExportingPdf ? 'Exporting PDF...' : 'Export PDF'}
          </Button>
          <Button
            size="sm"
            variant="outline"
            icon={Download}
            onClick={handleExportCsv}
            disabled={isLoading || !portfolio}
          >
            Export CSV
          </Button>
          <Button
            size="sm"
            variant="ghost"
            icon={RefreshCw}
            onClick={fetchPortfolio}
            disabled={isLoading}
          >
            Refresh
          </Button>
        </div>
      </div>

      {/* Period Filter Bar */}
      <Card>
        <CardBody className="p-4 space-y-3">
          <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
            <div className="flex flex-wrap gap-1 bg-slate-100 p-1 rounded-xl">
              {PERIOD_OPTIONS.map((opt) => (
                <button
                  key={opt.key}
                  type="button"
                  onClick={() => handleSelectPeriod(opt.key)}
                  className={`px-3 py-1.5 text-xs font-semibold rounded-lg transition-colors ${
                    period === opt.key
                      ? 'bg-white text-slate-900 shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>

            {portfolio?.generated_at && (
              <span className="text-[11px] text-slate-400 font-mono">
                Synced: {portfolio.generated_at} BST
              </span>
            )}
          </div>

          {period === 'custom' && (
            <form
              onSubmit={handleApplyCustomRange}
              className="pt-2 border-t border-slate-100 flex flex-wrap items-end gap-3"
            >
              <div>
                <label htmlFor="portfolio-start-date" className="block text-[11px] font-semibold text-slate-600 mb-1">
                  Start Date
                </label>
                <input
                  id="portfolio-start-date"
                  type="date"
                  value={customStart}
                  onChange={(e) => setCustomStart(e.target.value)}
                  className="px-2.5 py-1.5 text-xs rounded-lg border border-slate-300 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500"
                  required
                />
              </div>
              <div>
                <label htmlFor="portfolio-end-date" className="block text-[11px] font-semibold text-slate-600 mb-1">
                  End Date
                </label>
                <input
                  id="portfolio-end-date"
                  type="date"
                  value={customEnd}
                  onChange={(e) => setCustomEnd(e.target.value)}
                  className="px-2.5 py-1.5 text-xs rounded-lg border border-slate-300 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500"
                  required
                />
              </div>
              <Button type="submit" size="sm" variant="primary" icon={Calendar}>
                Apply Range
              </Button>
            </form>
          )}
        </CardBody>
      </Card>

      {error && (
        <AlertBanner
          variant="error"
          title="Portfolio Analytics Error"
          message={error}
          onClose={() => setError(null)}
        />
      )}

      {isLoading ? (
        <div className="py-16 flex justify-center">
          <LoadingSpinner size="lg" text="Computing USD listed volume and BDT payout metrics..." />
        </div>
      ) : (
        <>
          {/* KPI Summary Grid */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {/* 1. GPC Listed Volume (USD) */}
            <Card className="border-indigo-200 bg-indigo-50/20">
              <CardBody className="p-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-indigo-700">GPC Listed Volume (USD)</span>
                  <Layers className="w-4 h-4 text-indigo-500" />
                </div>
                <p className="text-2xl font-bold text-slate-900 mt-1.5 font-mono">
                  ${summary.gpc_usd ?? '0.00'}
                </p>
                <div className="flex items-center justify-between text-[11px] mt-1.5 text-slate-600">
                  <span>
                    <strong>{summary.gpc_count ?? 0}</strong> active GPC (USD listed)
                  </span>
                  {(summary.gpc_refunded_count || 0) > 0 && (
                    <span className="text-rose-600 font-medium">
                      Reversed: {summary.gpc_refunded_count} (${summary.gpc_refunded_usd})
                    </span>
                  )}
                </div>
              </CardBody>
            </Card>

            {/* 2. Coupon Listed Volume (USD) */}
            <Card className="border-violet-200 bg-violet-50/20">
              <CardBody className="p-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-violet-700">Coupon Listed Volume (USD)</span>
                  <TrendingUp className="w-4 h-4 text-violet-500" />
                </div>
                <p className="text-2xl font-bold text-slate-900 mt-1.5 font-mono">
                  ${summary.coupon_usd ?? '0.00'}
                </p>
                <div className="flex items-center justify-between text-[11px] mt-1.5 text-slate-600">
                  <span>
                    <strong>{summary.coupon_count ?? 0}</strong> active Coupon (USD listed)
                  </span>
                  {(summary.coupon_refunded_count || 0) > 0 && (
                    <span className="text-rose-600 font-medium">
                      Reversed: {summary.coupon_refunded_count} (${summary.coupon_refunded_usd})
                    </span>
                  )}
                </div>
              </CardBody>
            </Card>

            {/* 3. Combined Net Listed Volume (USD) & Reversed Separation */}
            <Card className="border-slate-200">
              <CardBody className="p-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-slate-700">Combined Net Volume (USD)</span>
                  <RotateCcw className="w-4 h-4 text-slate-400" />
                </div>
                <p className="text-2xl font-bold text-slate-900 mt-1.5 font-mono">
                  ${summary.total_usd ?? '0.00'}
                </p>
                <div className="flex items-center justify-between text-[11px] mt-1.5 text-slate-500">
                  <span>
                    <strong>{summary.total_items_count ?? 0}</strong> active items (USD listed)
                  </span>
                  <span className="text-rose-600">
                    Reversed: {summary.total_refunded_count ?? 0} (${summary.total_refunded_usd ?? '0.00'})
                  </span>
                </div>
              </CardBody>
            </Card>

            {/* 4. Total Paid / Disbursed BDT */}
            <Card className="border-emerald-200 bg-emerald-50/20">
              <CardBody className="p-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-emerald-700">Total Paid (Disbursed)</span>
                  <CheckCircle2 className="w-4 h-4 text-emerald-600" />
                </div>
                <p className="text-2xl font-bold text-emerald-900 mt-1.5 font-mono">
                  ৳{summary.paid_bdt ?? '0.00'}
                </p>
                <div className="flex items-center justify-between text-[11px] mt-1.5 text-emerald-700">
                  <span>
                    <strong>{summary.paid_count ?? 0}</strong> paid payouts in period
                  </span>
                  <span>All-Time: ৳{summary.lifetime_paid_bdt ?? '0.00'}</span>
                </div>
              </CardBody>
            </Card>

            {/* 5. Pending Payout Obligations (BDT) */}
            <Card className="border-amber-200 bg-amber-50/20">
              <CardBody className="p-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-amber-700">Pending Payouts</span>
                  <Clock className="w-4 h-4 text-amber-600" />
                </div>
                <p className="text-2xl font-bold text-amber-900 mt-1.5 font-mono">
                  ৳{summary.pending_payout_bdt ?? '0.00'}
                </p>
                <div className="flex items-center justify-between text-[11px] mt-1.5 text-amber-700">
                  <span>
                    <strong>{summary.pending_payout_count ?? 0}</strong> queued in FIFO
                  </span>
                  <span>Period Pending: ৳{summary.period_pending_payout_bdt ?? '0.00'}</span>
                </div>
              </CardBody>
            </Card>

            {/* 6. Net Balance Standing (BDT) */}
            <Card className="border-slate-200 bg-slate-50/60">
              <CardBody className="p-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-slate-700">Net Balance Standing</span>
                  <Wallet className="w-4 h-4 text-slate-500" />
                </div>
                <p className="text-2xl font-bold text-slate-900 mt-1.5 font-mono">
                  ৳{summary.net_standing_bdt ?? '0.00'}
                </p>
                <div className="flex items-center justify-between text-[11px] mt-1.5 text-slate-500">
                  <span>User Wallets: ৳{summary.available_user_balance_bdt ?? '0.00'}</span>
                  {(summary.outstanding_recovery_paisa || 0) > 0 && (
                    <span className="text-rose-600">
                      Recovery: ৳{summary.outstanding_recovery_bdt}
                    </span>
                  )}
                </div>
              </CardBody>
            </Card>
          </div>

          {/* Payment Method Breakdown (BDT) */}
          <Card>
            <CardHeader
              title="Payment Method Breakdown"
              subtitle="Disbursed BDT, pending queue obligations, and transaction counts across all payout rails"
              action={
                <Badge variant="primary" size="sm">
                  <CreditCard className="w-3.5 h-3.5 mr-1" />
                  {methods.length} Rails
                </Badge>
              }
            />
            <CardBody className="p-0">
              <Table>
                <TableHead>
                  <tr>
                    <TableCell isHeader>Payment Method</TableCell>
                    <TableCell isHeader className="text-right">Paid Count</TableCell>
                    <TableCell isHeader className="text-right">Paid Disbursed (BDT)</TableCell>
                    <TableCell isHeader className="text-right">Pending Count</TableCell>
                    <TableCell isHeader className="text-right">Pending (BDT)</TableCell>
                    <TableCell isHeader className="w-48">Disbursement Share</TableCell>
                  </tr>
                </TableHead>
                <TableBody>
                  {methods.map((m) => {
                    const styles = getMethodBadgeClasses(m.key || m.method);
                    const pct = Math.min(100, Math.max(0, Number(m.share_pct || 0)));
                    return (
                      <TableRow key={m.key || m.method} className="hover:bg-slate-50/50">
                        <TableCell>
                          <span className={`inline-flex items-center px-2.5 py-0.5 rounded text-xs font-semibold border ${styles.pill}`}>
                            {m.method}
                          </span>
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs font-semibold text-slate-800">
                          {m.paid_count ?? 0}
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs font-bold text-emerald-700">
                          ৳{m.paid_bdt ?? '0.00'}
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs text-slate-600">
                          {m.pending_count ?? 0}
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs text-amber-700 font-medium">
                          ৳{m.pending_bdt ?? '0.00'}
                        </TableCell>
                        <TableCell>
                          <div className="flex items-center gap-2">
                            <div className="flex-1 h-2 bg-slate-100 rounded-full overflow-hidden">
                              <div
                                className={`h-full rounded-full ${styles.bar}`}
                                style={{ width: `${pct}%` }}
                              />
                            </div>
                            <span className="font-mono text-[11px] text-slate-600 w-12 text-right">
                              {pct.toFixed(1)}%
                            </span>
                          </div>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </CardBody>
          </Card>

          {/* Day-Wise & Month-by-Month Time-Series Breakdown */}
          <Card>
            <CardHeader
              title={seriesView === 'monthly' ? 'Month-by-Month Portfolio Breakdown' : 'Day-by-Day Portfolio Breakdown'}
              subtitle="GPC & Coupon USD listed price volume vs disbursed BDT across Asia/Dhaka calendar boundaries"
              action={
                <div className="flex items-center gap-1 bg-slate-100 p-1 rounded-lg">
                  <button
                    type="button"
                    onClick={() => setSeriesView('daily')}
                    className={`px-2.5 py-1 text-xs font-semibold rounded-md transition-colors ${
                      seriesView === 'daily'
                        ? 'bg-white text-slate-900 shadow-xs'
                        : 'text-slate-600 hover:text-slate-900'
                    }`}
                  >
                    Day-Wise ({dailyRows.length})
                  </button>
                  <button
                    type="button"
                    onClick={() => setSeriesView('monthly')}
                    className={`px-2.5 py-1 text-xs font-semibold rounded-md transition-colors ${
                      seriesView === 'monthly'
                        ? 'bg-white text-slate-900 shadow-xs'
                        : 'text-slate-600 hover:text-slate-900'
                    }`}
                  >
                    Month-by-Month ({monthlyRows.length})
                  </button>
                </div>
              }
            />

            {activeSeriesRows.length === 0 ? (
              <div className="p-12 text-center text-xs text-slate-400">
                <BarChart3 className="w-8 h-8 text-slate-300 mx-auto mb-2" />
                No portfolio activity recorded in this time window.
              </div>
            ) : (
              <>
                {/* Visual Comparison Bars */}
                <div className="p-4 border-b border-slate-100 bg-slate-50/40 space-y-2.5">
                  <div className="flex items-center justify-between text-[11px] text-slate-500">
                    <span className="font-semibold text-slate-700">Visual Volume Comparison</span>
                    <div className="flex items-center gap-4">
                      <span className="inline-flex items-center gap-1.5">
                        <span className="w-2.5 h-2.5 rounded-sm bg-indigo-500 inline-block" />
                        Net Listed Volume (USD)
                      </span>
                      <span className="inline-flex items-center gap-1.5">
                        <span className="w-2.5 h-2.5 rounded-sm bg-emerald-500 inline-block" />
                        Paid Disbursed (BDT)
                      </span>
                    </div>
                  </div>

                  <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
                    {activeSeriesRows.slice(0, 14).map((row) => {
                      const usdPct = Math.min(100, Math.round((Number(row.net_usd_cents || 0) / maxUsdCents) * 100));
                      const paidPct = Math.min(100, Math.round((Number(row.paid_paisa || 0) / maxPaidPaisa) * 100));
                      return (
                        <div key={`bar-${row.key}`} className="grid grid-cols-12 items-center gap-2 text-xs">
                          <div className="col-span-3 sm:col-span-2 font-mono text-[11px] text-slate-600 truncate" title={row.label}>
                            {seriesView === 'monthly' ? row.label : row.date}
                          </div>
                          <div className="col-span-6 sm:col-span-7 space-y-1">
                            <div className="w-full h-1.5 bg-slate-200/70 rounded-full overflow-hidden">
                              <div className="h-full bg-indigo-500 rounded-full" style={{ width: `${usdPct}%` }} />
                            </div>
                            <div className="w-full h-1.5 bg-slate-200/70 rounded-full overflow-hidden">
                              <div className="h-full bg-emerald-500 rounded-full" style={{ width: `${paidPct}%` }} />
                            </div>
                          </div>
                          <div className="col-span-3 text-right font-mono text-[11px] text-slate-700 whitespace-nowrap">
                            <span className="text-indigo-700 font-semibold">${row.net_usd ?? '0.00'}</span>
                            <span className="text-slate-300 mx-1">/</span>
                            <span className="text-emerald-700 font-semibold">৳{row.paid_bdt ?? '0.00'}</span>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>

                {/* Detailed Breakdown Table */}
                <Table>
                  <TableHead>
                    <tr>
                      <TableCell isHeader>{seriesView === 'monthly' ? 'Month' : 'Date'}</TableCell>
                      <TableCell isHeader className="text-right">GPC (USD)</TableCell>
                      <TableCell isHeader className="text-right">Coupon (USD)</TableCell>
                      <TableCell isHeader className="text-right">Reversed (USD)</TableCell>
                      <TableCell isHeader className="text-right">Net Listed (USD)</TableCell>
                      <TableCell isHeader className="text-right">Paid Payouts (BDT)</TableCell>
                      <TableCell isHeader className="text-right">Pending (BDT)</TableCell>
                    </tr>
                  </TableHead>
                  <TableBody>
                    {activeSeriesRows.map((row) => (
                      <TableRow key={row.key} className="hover:bg-slate-50/50">
                        <TableCell className="font-mono text-xs font-semibold text-slate-800 whitespace-nowrap">
                          {seriesView === 'monthly' ? row.label : row.date}
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs text-slate-700">
                          <div>${row.gpc_usd ?? '0.00'}</div>
                          <span className="text-[10px] text-slate-400">{row.gpc_count} items</span>
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs text-slate-700">
                          <div>${row.coupon_usd ?? '0.00'}</div>
                          <span className="text-[10px] text-slate-400">{row.coupon_count} items</span>
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs">
                          {row.refunded_count > 0 ? (
                            <span className="text-rose-600 font-medium">
                              -${row.refunded_usd ?? '0.00'} ({row.refunded_count})
                            </span>
                          ) : (
                            <span className="text-slate-300">—</span>
                          )}
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs font-bold text-indigo-700">
                          ${row.net_usd ?? '0.00'}
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs font-bold text-emerald-700">
                          <div>৳{row.paid_bdt ?? '0.00'}</div>
                          <span className="text-[10px] text-slate-400 font-normal">{row.paid_count} paid</span>
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs text-amber-700">
                          {row.pending_paisa > 0 ? `৳${row.pending_bdt} (${row.pending_count})` : '—'}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </>
            )}
          </Card>
        </>
      )}
    </div>
  );
}

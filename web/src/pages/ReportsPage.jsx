import React, { useState, useEffect, useCallback } from 'react';
import {
  BarChart3,
  Download,
  FileText,
  Calendar,
  RefreshCw,
  TrendingUp,
  DollarSign,
  CheckCircle2,
  AlertTriangle,
  Layers,
  ArrowRight,
  Clock,
  Users,
  CreditCard,
  ShieldCheck,
  Search,
  Check,
  Percent,
} from 'lucide-react';
import { Card, CardHeader, CardBody } from '../components/common/Card';
import { Table, TableHead, TableBody, TableRow, TableCell } from '../components/common/Table';
import { Button } from '../components/common/Button';
import { Badge } from '../components/common/Badge';
import { AlertBanner } from '../components/common/AlertBanner';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { reportsApi } from '../api/reports';

const CATEGORIES = [
  { id: 'daily_summary', title: 'Daily & Executive Summary', desc: 'Total orders, verified volume, payouts, and net daily settlement.' },
  { id: 'order_performance', title: 'Order Performance & Verification', desc: 'Google Play auto-verification rates, processing time, rejection stats.' },
  { id: 'gpc_vs_coupon', title: 'GPC vs Coupon Volume', desc: 'Comparative volume, discount efficiency, and redemption margins.' },
  { id: 'user_activity', title: 'User Registration & KYC Activity', desc: 'New user onboarding, active accounts, and compliance flags.' },
  { id: 'withdrawals_settlement', title: 'Withdrawal Settlement Report', desc: 'Completed and pending payouts across bKash, Nagad, Rocket, Upay, Cellfin, and USDT.' },
  { id: 'ledger_reconciliation', title: 'Double-Entry Ledger Reconciliation', desc: 'Immutable balance validation and 0-paisa discrepancy audit.' },
];

const PRESETS = [
  { id: 'today', label: 'Today' },
  { id: 'yesterday', label: 'Yesterday' },
  { id: 'last_7_days', label: 'Last 7 Days' },
  { id: 'last_30_days', label: 'Last 30 Days' },
  { id: 'this_month', label: 'This Month' },
  { id: 'previous_month', label: 'Previous Month' },
  { id: 'custom', label: 'Custom' },
];

export function ReportsPage() {
  const [selectedType, setSelectedType] = useState('daily_summary');
  const [selectedPreset, setSelectedPreset] = useState('today');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [searchQuery, setSearchQuery] = useState('');

  const [reportData, setReportData] = useState(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isExportingCsv, setIsExportingCsv] = useState(false);
  const [isExportingPdf, setIsExportingPdf] = useState(false);
  const [error, setError] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);

  const fetchReport = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const params = {
        type: selectedType,
      };

      if (selectedPreset === 'custom') {
        if (startDate) params.start_date = startDate;
        if (endDate) params.end_date = endDate;
      } else if (selectedPreset) {
        params.preset = selectedPreset;
      }

      const res = await reportsApi.getReport(params);
      if (res && res.report) {
        setReportData(res.report);
      } else {
        setReportData(null);
      }
    } catch (err) {
      console.error('Failed to load report:', err);
      setError(err.message || 'Failed to load report.');
    } finally {
      setIsLoading(false);
    }
  }, [selectedType, selectedPreset, startDate, endDate]);

  useEffect(() => {
    fetchReport();
  }, [fetchReport]);

  const handlePresetChange = (presetId) => {
    setSelectedPreset(presetId);
    if (presetId !== 'custom') {
      setStartDate('');
      setEndDate('');
    }
  };

  const handleExport = async (format) => {
    if (format === 'pdf') setIsExportingPdf(true);
    else setIsExportingCsv(true);
    setError(null);

    try {
      const params = {
        type: selectedType,
        format,
      };

      if (selectedPreset === 'custom') {
        if (startDate) params.start_date = startDate;
        if (endDate) params.end_date = endDate;
      } else if (selectedPreset) {
        params.preset = selectedPreset;
      }

      await reportsApi.downloadExport(params);
      setSuccessMsg(`Report exported successfully as ${format.toUpperCase()}.`);
    } catch (err) {
      setError(err.message || `Failed to export ${format.toUpperCase()} report.`);
    } finally {
      if (format === 'pdf') setIsExportingPdf(false);
      else setIsExportingCsv(false);
    }
  };

  const currentCategory = CATEGORIES.find((c) => c.id === selectedType) || CATEGORIES[0];

  // Filter rows locally if search query is provided
  const rawRows = reportData?.rows || [];
  const filteredRows = searchQuery.trim()
    ? rawRows.filter((r) =>
        Object.values(r).some((v) =>
          String(v).toLowerCase().includes(searchQuery.toLowerCase())
        )
      )
    : rawRows;

  // Executive overview metric extractions
  const summary = reportData?.summary || {};

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
              <BarChart3 className="w-5 h-5 text-indigo-600" />
              Financial Reports & Analytics
            </h2>
            <Badge variant="outline" className="text-[10px] text-indigo-700 bg-indigo-50 border-indigo-200">
              Asia/Dhaka (BST, UTC+6)
            </Badge>
          </div>
          <p className="text-xs text-slate-500 mt-1">
            Authoritative double-entry financial statements and operational audit reports.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="ghost"
            icon={RefreshCw}
            onClick={fetchReport}
            disabled={isLoading}
          >
            Refresh
          </Button>
          <Button
            size="sm"
            variant="outline"
            icon={Download}
            onClick={() => handleExport('csv')}
            disabled={isLoading || isExportingCsv}
          >
            {isExportingCsv ? 'Exporting...' : 'Export CSV'}
          </Button>
          <Button
            size="sm"
            icon={FileText}
            onClick={() => handleExport('pdf')}
            disabled={isLoading || isExportingPdf}
          >
            {isExportingPdf ? 'Exporting...' : 'Export PDF'}
          </Button>
        </div>
      </div>

      {/* Notifications */}
      {error && (
        <AlertBanner
          variant="error"
          title="Reporting Error"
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

      {/* Date Filter & Presets Toolbar */}
      <Card className="bg-slate-50/70 border-slate-200/80">
        <CardBody className="p-3 sm:p-4 space-y-3">
          <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
            <div className="flex items-center gap-1.5 overflow-x-auto pb-1 md:pb-0 scrollbar-none">
              <Calendar className="w-4 h-4 text-slate-400 mr-1 flex-shrink-0" />
              {PRESETS.map((p) => {
                const isActive = selectedPreset === p.id;
                return (
                  <button
                    key={p.id}
                    onClick={() => handlePresetChange(p.id)}
                    className={`px-2.5 py-1 text-xs font-medium rounded-md whitespace-nowrap transition-colors ${
                      isActive
                        ? 'bg-indigo-600 text-white shadow-sm'
                        : 'bg-white text-slate-600 hover:bg-slate-100 border border-slate-200'
                    }`}
                  >
                    {p.label}
                  </button>
                );
              })}
            </div>

            {selectedPreset === 'custom' && (
              <div className="flex items-center gap-2 flex-wrap">
                <div className="flex items-center gap-1">
                  <span className="text-xs text-slate-500 font-medium">From:</span>
                  <input
                    type="date"
                    value={startDate}
                    onChange={(e) => setStartDate(e.target.value)}
                    className="text-xs bg-white border border-slate-200 rounded px-2 py-1 text-slate-700 focus:outline-none focus:ring-1 focus:ring-indigo-500"
                  />
                </div>
                <div className="flex items-center gap-1">
                  <span className="text-xs text-slate-500 font-medium">To:</span>
                  <input
                    type="date"
                    value={endDate}
                    onChange={(e) => setEndDate(e.target.value)}
                    className="text-xs bg-white border border-slate-200 rounded px-2 py-1 text-slate-700 focus:outline-none focus:ring-1 focus:ring-indigo-500"
                  />
                </div>
                <Button size="xs" variant="primary" onClick={fetchReport} disabled={isLoading}>
                  Apply
                </Button>
              </div>
            )}
          </div>
        </CardBody>
      </Card>

      {/* Category Tabs */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
        {CATEGORIES.map((cat) => {
          const isSelected = selectedType === cat.id;
          return (
            <button
              key={cat.id}
              onClick={() => setSelectedType(cat.id)}
              className={`p-3 rounded-lg border text-left transition-all flex flex-col justify-between ${
                isSelected
                  ? 'border-indigo-600 bg-indigo-50/50 shadow-sm ring-1 ring-indigo-600'
                  : 'border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50/50'
              }`}
            >
              <div className="text-xs font-semibold text-slate-900 truncate">{cat.title}</div>
              <span className="text-[10px] text-slate-500 line-clamp-2 mt-1">{cat.desc}</span>
            </button>
          );
        })}
      </div>

      {/* Executive Overview KPI Summary */}
      {summary && Object.keys(summary).length > 0 && (
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
          <Card className="bg-white border-slate-200">
            <CardBody className="p-3">
              <span className="text-[10px] uppercase font-semibold text-slate-400 block tracking-wider">
                Total Orders
              </span>
              <span className="text-lg font-bold text-slate-900 mt-0.5 block">
                {summary.total_orders?.toLocaleString?.() ?? summary.total_orders ?? 0}
              </span>
              <span className="text-[11px] text-emerald-600 font-medium flex items-center gap-1 mt-0.5">
                <CheckCircle2 className="w-3 h-3" /> {summary.approved_orders ?? 0} approved
              </span>
            </CardBody>
          </Card>

          <Card className="bg-white border-slate-200">
            <CardBody className="p-3">
              <span className="text-[10px] uppercase font-semibold text-slate-400 block tracking-wider">
                Total Rewards
              </span>
              <span className="text-lg font-bold text-indigo-700 mt-0.5 block">
                ৳{summary.total_reward_bdt ?? '0.00'}
              </span>
              <span className="text-[11px] text-slate-500 font-medium mt-0.5 block">
                {summary.pending_orders ?? 0} pending review
              </span>
            </CardBody>
          </Card>

          <Card className="bg-white border-slate-200">
            <CardBody className="p-3">
              <span className="text-[10px] uppercase font-semibold text-slate-400 block tracking-wider">
                Withdrawals
              </span>
              <span className="text-lg font-bold text-slate-900 mt-0.5 block">
                {summary.total_withdrawals?.toLocaleString?.() ?? summary.total_withdrawals ?? 0}
              </span>
              <span className="text-[11px] text-emerald-600 font-medium flex items-center gap-1 mt-0.5">
                <CheckCircle2 className="w-3 h-3" /> {summary.completed_withdrawals ?? 0} completed
              </span>
            </CardBody>
          </Card>

          <Card className="bg-white border-slate-200">
            <CardBody className="p-3">
              <span className="text-[10px] uppercase font-semibold text-slate-400 block tracking-wider">
                Total Payout
              </span>
              <span className="text-lg font-bold text-emerald-700 mt-0.5 block">
                ৳{summary.total_payout_bdt ?? '0.00'}
              </span>
              <span className="text-[11px] text-amber-600 font-medium mt-0.5 block">
                {summary.pending_withdrawals ?? 0} pending payout
              </span>
            </CardBody>
          </Card>

          <Card className="bg-white border-slate-200">
            <CardBody className="p-3">
              <span className="text-[10px] uppercase font-semibold text-slate-400 block tracking-wider">
                Active Users
              </span>
              <span className="text-lg font-bold text-slate-900 mt-0.5 block">
                {summary.active_users?.toLocaleString?.() ?? summary.active_users ?? 0}
              </span>
              <span className="text-[11px] text-indigo-600 font-medium mt-0.5 block">
                +{summary.new_users ?? 0} new in period
              </span>
            </CardBody>
          </Card>

          <Card className="bg-white border-slate-200">
            <CardBody className="p-3">
              <span className="text-[10px] uppercase font-semibold text-slate-400 block tracking-wider">
                Refunds
              </span>
              <span className="text-lg font-bold text-amber-700 mt-0.5 block">
                ৳{summary.total_refund_bdt ?? '0.00'}
              </span>
              <span className="text-[11px] text-slate-500 font-medium mt-0.5 block">
                {summary.rejected_orders ?? 0} rejected orders
              </span>
            </CardBody>
          </Card>
        </div>
      )}

      {/* Non-Executive Summary Metrics Cards */}
      {selectedType !== 'daily_summary' && reportData && reportData.summary && (() => {
        const globalKeys = new Set([
          'total_orders', 'approved_orders', 'verified_orders', 'pending_orders',
          'rejected_orders', 'total_reward_bdt', 'total_volume_paisa', 'total_volume_bdt',
          'total_withdrawals', 'completed_withdrawals', 'pending_withdrawals',
          'total_payout_paisa', 'total_payout_bdt', 'active_users', 'new_users',
          'total_refund_paisa', 'total_refund_bdt', 'refunded_orders'
        ]);
        const specificEntries = Object.entries(reportData.summary).filter(([k]) => !globalKeys.has(k));
        if (specificEntries.length === 0) return null;
        return (
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            {specificEntries.map(([key, val]) => (
              <Card key={key} className="bg-slate-50/50">
                <CardBody className="p-4">
                  <span className="text-[10px] uppercase font-semibold text-slate-400 block tracking-wider">
                    {key.replace(/_/g, ' ')}
                  </span>
                  <span className="text-lg font-bold text-slate-900 mt-1 block">
                    {typeof val === 'number' && key.includes('paisa')
                      ? `৳${(val / 100).toLocaleString()}`
                      : typeof val === 'number'
                      ? val.toLocaleString()
                      : String(val)}
                  </span>
                </CardBody>
              </Card>
            ))}
          </div>
        );
      })()}

      {/* Visual Analytics Banner */}
      {selectedType === 'gpc_vs_coupon' && summary.total_orders > 0 && (
        <Card className="p-4 bg-gradient-to-r from-indigo-50/50 via-slate-50/50 to-emerald-50/50 border border-slate-200">
          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs font-semibold text-slate-700">
              <span>GPC Volume: ৳{summary.gpc_volume_bdt} ({summary.total_gpc_orders} orders)</span>
              <span>Coupon Volume: ৳{summary.coupon_volume_bdt} ({summary.total_coupon_orders} orders)</span>
            </div>
            <div className="w-full bg-slate-200 h-2.5 rounded-full overflow-hidden flex">
              <div
                className="bg-indigo-600 h-full transition-all duration-500"
                style={{
                  width: `${(summary.total_gpc_orders / Math.max(summary.total_orders, 1)) * 100}%`,
                }}
                title="GPC Share"
              />
              <div
                className="bg-emerald-500 h-full transition-all duration-500"
                style={{
                  width: `${(summary.total_coupon_orders / Math.max(summary.total_orders, 1)) * 100}%`,
                }}
                title="Coupon Share"
              />
            </div>
          </div>
        </Card>
      )}

      {selectedType === 'order_performance' && summary.total_orders > 0 && (
        <Card className="p-4 bg-slate-50/60 border border-slate-200">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <div className="flex justify-between text-xs font-medium text-slate-600 mb-1">
                <span>Verification Success Rate</span>
                <span className="font-semibold text-slate-900">{summary.verification_success_rate}</span>
              </div>
              <div className="w-full bg-slate-200 h-2 rounded-full overflow-hidden">
                <div
                  className="bg-emerald-500 h-full"
                  style={{
                    width: `${summary.verification_success_rate || '0%'}`,
                  }}
                />
              </div>
            </div>
            <div>
              <div className="flex justify-between text-xs font-medium text-slate-600 mb-1">
                <span>Auto-Verification Rate</span>
                <span className="font-semibold text-slate-900">{summary.auto_verification_rate}</span>
              </div>
              <div className="w-full bg-slate-200 h-2 rounded-full overflow-hidden">
                <div
                  className="bg-indigo-600 h-full"
                  style={{
                    width: `${summary.auto_verification_rate || '0%'}`,
                  }}
                />
              </div>
            </div>
          </div>
        </Card>
      )}

      {/* Report Table Card */}
      <Card>
        <CardHeader className="p-4 border-b border-slate-100 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-slate-900">{reportData?.title || currentCategory.title}</h3>
            <p className="text-xs text-slate-400 mt-0.5">
              Period: <span className="font-semibold text-indigo-600">{reportData?.period || 'Today'}</span> • Generated: {reportData?.generated_at || 'Now (BST)'} • Timezone: Asia/Dhaka (+06:00)
            </p>
          </div>
          <div className="flex items-center gap-3">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                placeholder="Search table..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="text-xs bg-slate-50 border border-slate-200 rounded-md pl-8 pr-2.5 py-1 w-36 sm:w-48 text-slate-800 placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-indigo-500"
              />
            </div>
            <div className="text-xs text-slate-500 font-medium whitespace-nowrap">
              Showing {filteredRows.length} of {rawRows.length}
            </div>
          </div>
        </CardHeader>

        {isLoading ? (
          <div className="flex items-center justify-center p-12">
            <LoadingSpinner size="lg" />
          </div>
        ) : filteredRows.length === 0 ? (
          <div className="p-12 text-center text-slate-500">
            <FileText className="w-10 h-10 text-slate-300 mx-auto mb-3" />
            <p className="text-sm font-medium text-slate-700">No Records Found</p>
            <p className="text-xs text-slate-500 mt-1">
              {searchQuery
                ? 'No table entries matched your search query.'
                : 'Zero records available for the current reporting period.'}
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <Table>
              <TableHead>
                <tr>
                  {reportData.columns?.map((col, idx) => (
                    <TableCell key={idx} isHeader>
                      {col}
                    </TableCell>
                  ))}
                </tr>
              </TableHead>
              <TableBody>
                {filteredRows.map((row, rowIdx) => (
                  <TableRow key={rowIdx} className="hover:bg-slate-50/50">
                    {Object.values(row).map((cellVal, cellIdx) => (
                      <TableCell key={cellIdx} className="text-xs text-slate-700">
                        {String(cellVal)}
                      </TableCell>
                    ))}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </Card>
    </div>
  );
}

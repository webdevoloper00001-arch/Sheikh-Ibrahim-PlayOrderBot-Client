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
} from 'lucide-react';
import { Card, CardHeader, CardBody } from '../components/common/Card';
import { Table, TableHead, TableBody, TableRow, TableCell } from '../components/common/Table';
import { Button } from '../components/common/Button';
import { Badge } from '../components/common/Badge';
import { AlertBanner } from '../components/common/AlertBanner';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { reportsApi } from '../api/reports';

const CATEGORIES = [
  { id: 'daily_summary', title: 'Daily Transaction Summary', desc: 'Total orders, verified volume, payouts, and net daily settlement.' },
  { id: 'order_performance', title: 'Order Performance & Verification', desc: 'Google Play auto-verification rates, processing time, rejection stats.' },
  { id: 'gpc_vs_coupon', title: 'GPC vs Coupon Volume', desc: 'Comparative volume, discount efficiency, and redemption margins.' },
  { id: 'user_activity', title: 'User Registration & KYC Activity', desc: 'New user onboarding, active accounts, and compliance flags.' },
  { id: 'withdrawals_settlement', title: 'Withdrawal Settlement Report', desc: 'Completed and pending payouts across bKash, Nagad, Cellfin, and USDT.' },
  { id: 'ledger_reconciliation', title: 'Double-Entry Ledger Reconciliation', desc: 'Immutable balance validation and 0-paisa discrepancy audit.' },
];

export function ReportsPage() {
  const [selectedType, setSelectedType] = useState('daily_summary');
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
      const res = await reportsApi.getReport({ type: selectedType });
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
  }, [selectedType]);

  useEffect(() => {
    fetchReport();
  }, [fetchReport]);

  const handleExport = async (format) => {
    if (format === 'pdf') setIsExportingPdf(true);
    else setIsExportingCsv(true);
    setError(null);

    try {
      await reportsApi.downloadExport({ type: selectedType, format });
      setSuccessMsg(`Report exported successfully as ${format.toUpperCase()}.`);
    } catch (err) {
      setError(err.message || `Failed to export ${format.toUpperCase()} report.`);
    } finally {
      if (format === 'pdf') setIsExportingPdf(false);
      else setIsExportingCsv(false);
    }
  };

  const currentCategory = CATEGORIES.find((c) => c.id === selectedType) || CATEGORIES[0];

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            <BarChart3 className="w-5 h-5 text-indigo-600" />
            Financial Reports & Analytics
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            Authoritative financial statements and operational audit reports generated in Asia/Dhaka (+06:00).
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

      {/* Summary Metrics Cards */}
      {reportData && reportData.summary && Object.keys(reportData.summary).length > 0 && (
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          {Object.entries(reportData.summary).map(([key, val]) => (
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
      )}

      {/* Report Table Card */}
      <Card>
        <CardHeader className="p-4 border-b border-slate-100 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-slate-900">{reportData?.title || currentCategory.title}</h3>
            <p className="text-xs text-slate-400 mt-0.5">
              Generated: {reportData?.generated_at || 'Now (BST)'} • Timezone: Asia/Dhaka (+06:00)
            </p>
          </div>
          <div className="text-xs text-slate-500 font-medium">
            Showing top {reportData?.rows?.length || 0} records
          </div>
        </CardHeader>

        {isLoading ? (
          <div className="flex items-center justify-center p-12">
            <LoadingSpinner size="lg" />
          </div>
        ) : !reportData || !reportData.rows || reportData.rows.length === 0 ? (
          <div className="p-12 text-center text-slate-500">
            <FileText className="w-10 h-10 text-slate-300 mx-auto mb-3" />
            <p className="text-sm font-medium text-slate-700">No Data Available</p>
            <p className="text-xs text-slate-500 mt-1">
              Zero records available for the current reporting query.
            </p>
          </div>
        ) : (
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
              {reportData.rows.map((row, rowIdx) => (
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
        )}
      </Card>
    </div>
  );
}

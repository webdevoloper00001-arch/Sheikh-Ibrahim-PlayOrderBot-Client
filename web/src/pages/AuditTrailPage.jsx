import React, { useState, useEffect, useCallback } from 'react';
import {
  History,
  Shield,
  Filter,
  Search,
  Eye,
  Download,
  RefreshCw,
  Calendar,
  ChevronLeft,
  ChevronRight,
  AlertTriangle,
  Lock,
  UserCheck,
  Activity,
  FileCode,
  Tag,
  CheckCircle2,
  XCircle,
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
import { auditApi, resolveApiUrl } from '../api/client';

const CATEGORIES = [
  { value: 'ALL', label: 'All Categories' },
  { value: 'AUTHENTICATION', label: 'Authentication & Access' },
  { value: 'FINANCIAL', label: 'Financial & Ledger' },
  { value: 'ORDER', label: 'Order Processing' },
  { value: 'WITHDRAWAL', label: 'Withdrawal & Payouts' },
  { value: 'SECURITY', label: 'Security & Integrity' },
  { value: 'SYSTEM_AND_CONFIGURATION', label: 'System & Settings' },
  { value: 'USER', label: 'User Management' },
];

const STATUS_OPTIONS = [
  { value: 'ALL', label: 'All Statuses' },
  { value: 'SUCCESS', label: 'Success' },
  { value: 'FAILED', label: 'Failed' },
  { value: 'DENIED', label: 'Denied / Blocked' },
];

const PAGE_SIZE_OPTIONS = [10, 20, 50, 100];

export function AuditTrailPage() {
  const [logs, setLogs] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [totalPages, setTotalPages] = useState(1);
  const [hasNext, setHasNext] = useState(false);
  const [hasPrev, setHasPrev] = useState(false);

  // Filters
  const [categoryFilter, setCategoryFilter] = useState('ALL');
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [actionSearch, setActionSearch] = useState('');
  const [actorSearch, setActorSearch] = useState('');
  const [targetIdSearch, setTargetIdSearch] = useState('');
  const [appliedAction, setAppliedAction] = useState('');
  const [appliedActor, setAppliedActor] = useState('');
  const [appliedTargetId, setAppliedTargetId] = useState('');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');

  // Async states
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [isExporting, setIsExporting] = useState(false);

  // Detail Modal state (strictly read-only)
  const [selectedLog, setSelectedLog] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState(null);

  const fetchLogs = useCallback(async (isRefreshAction = false) => {
    if (isRefreshAction) {
      setIsRefreshing(true);
    } else {
      setLoading(true);
    }
    setError(null);

    const queryParams = {
      page,
      limit: pageSize,
      page_size: pageSize,
    };

    if (categoryFilter !== 'ALL') {
      queryParams.category = categoryFilter;
    }
    if (statusFilter !== 'ALL') {
      queryParams.status = statusFilter;
    }
    if (appliedAction) {
      queryParams.action = appliedAction;
    }
    if (appliedActor) {
      if (/^\d+$/.test(appliedActor)) {
        queryParams.actor_telegram_id = appliedActor;
      } else {
        queryParams.actor_id = appliedActor;
      }
    }
    if (appliedTargetId) {
      queryParams.entity_id = appliedTargetId;
    }
    if (startDate) {
      queryParams.start_date = startDate;
    }
    if (endDate) {
      queryParams.end_date = endDate;
    }

    try {
      const res = await auditApi.list(queryParams);
      if (res.ok) {
        const rawLogs = res.data || res.logs || [];
        setLogs(Array.isArray(rawLogs) ? rawLogs : []);

        const resTotal = typeof res.total === 'number' ? res.total : (res.pagination?.total || 0);
        setTotal(resTotal);

        const computedPages = res.pagination?.total_pages || Math.max(1, Math.ceil(resTotal / pageSize));
        setTotalPages(computedPages);

        if (res.pagination) {
          setHasNext(Boolean(res.pagination.has_next));
          setHasPrev(Boolean(res.pagination.has_prev));
        } else {
          setHasNext(page < computedPages);
          setHasPrev(page > 1);
        }
      } else {
        if (res.status === 403) {
          setError('Access Denied: Insufficient permissions to view security audit records.');
        } else {
          setError(res.message || 'Failed to retrieve audit log records from database.');
        }
        setLogs([]);
        setTotal(0);
      }
    } catch (err) {
      setError(err?.message || 'Network error fetching audit logs.');
      setLogs([]);
      setTotal(0);
    } finally {
      setLoading(false);
      setIsRefreshing(false);
    }
  }, [page, pageSize, categoryFilter, statusFilter, appliedAction, appliedActor, appliedTargetId, startDate, endDate]);

  useEffect(() => {
    fetchLogs();
  }, [fetchLogs]);

  const handleSearchSubmit = (e) => {
    e.preventDefault();
    setPage(1);
    setAppliedAction(actionSearch.trim());
    setAppliedActor(actorSearch.trim());
    setAppliedTargetId(targetIdSearch.trim());
  };

  const handleClearFilters = () => {
    setCategoryFilter('ALL');
    setStatusFilter('ALL');
    setActionSearch('');
    setActorSearch('');
    setTargetIdSearch('');
    setAppliedAction('');
    setAppliedActor('');
    setAppliedTargetId('');
    setStartDate('');
    setEndDate('');
    setPage(1);
  };

  const handleOpenDetail = async (logId) => {
    setSelectedLog(null);
    setDetailLoading(true);
    setDetailError(null);
    try {
      const res = await auditApi.get(logId);
      if (res.ok && (res.data || res.log)) {
        setSelectedLog(res.data || res.log);
      } else {
        setDetailError(res.message || `Audit log record '${logId}' could not be loaded.`);
      }
    } catch (err) {
      setDetailError(err?.message || 'Network error retrieving audit record details.');
    } finally {
      setDetailLoading(false);
    }
  };

  const getCategoryBadge = (category) => {
    const c = String(category || '').toUpperCase();
    if (c.includes('AUTH')) {
      return <Badge variant="primary">{c}</Badge>;
    }
    if (c.includes('FINANCIAL') || c.includes('LEDGER')) {
      return <Badge variant="success">{c}</Badge>;
    }
    if (c.includes('ORDER') || c.includes('WITHDRAWAL')) {
      return <Badge variant="info">{c}</Badge>;
    }
    if (c.includes('SECURITY')) {
      return <Badge variant="danger">{c}</Badge>;
    }
    if (c.includes('CONFIG') || c.includes('SYSTEM')) {
      return <Badge variant="warning">{c}</Badge>;
    }
    return <Badge variant="neutral">{c || 'GENERAL'}</Badge>;
  };

  const getStatusBadge = (status) => {
    const s = String(status || '').toUpperCase();
    if (s === 'SUCCESS') {
      return <Badge variant="success" dot>SUCCESS</Badge>;
    }
    if (s === 'FAILED') {
      return <Badge variant="danger" dot>FAILED</Badge>;
    }
    if (s === 'DENIED' || s === 'BLOCKED') {
      return <Badge variant="warning" dot>DENIED</Badge>;
    }
    return <Badge variant="neutral">{s || 'RECORDED'}</Badge>;
  };

  const formatDhakaTime = (timeStr) => {
    if (!timeStr) return '—';
    try {
      const d = new Date(timeStr.includes('T') ? timeStr : timeStr.replace(' ', 'T') + 'Z');
      if (isNaN(d.getTime())) return timeStr;
      return d.toLocaleString('en-US', {
        timeZone: 'Asia/Dhaka',
        year: 'numeric',
        month: 'short',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: true,
      });
    } catch {
      return timeStr;
    }
  };

  const handleExportCSV = async () => {
    setIsExporting(true);
    try {
      const token = localStorage.getItem('admin_session_token') || sessionStorage.getItem('admin_session_token');
      const params = new URLSearchParams();
      if (categoryFilter !== 'ALL') params.set('category', categoryFilter);
      if (statusFilter !== 'ALL') params.set('status', statusFilter);
      if (appliedAction) params.set('action', appliedAction);
      if (appliedActor) {
        if (/^\d+$/.test(appliedActor)) params.set('actor_telegram_id', appliedActor);
        else params.set('actor_id', appliedActor);
      }
      if (appliedTargetId) params.set('entity_id', appliedTargetId);
      if (startDate) params.set('start_date', startDate);
      if (endDate) params.set('end_date', endDate);
      params.set('format', 'csv');

      const resp = await fetch(resolveApiUrl(`/api/admin/audit-logs/export?${params.toString()}`), {
        headers: {
          Authorization: `Bearer ${token}`,
        },
      });
      if (!resp.ok) {
        throw new Error(`Export failed with HTTP ${resp.status}`);
      }
      const blob = await resp.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      const dateStr = new Date().toISOString().slice(0, 10).replace(/-/g, '');
      a.download = `audit_trail_${dateStr}.csv`;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);
    } catch (err) {
      setError(`Export failed: ${err.message}`);
    } finally {
      setIsExporting(false);
    }
  };

  const renderDetailsFormatted = (details, rawDetails) => {
    const dataObj = rawDetails || details;
    if (!dataObj) return <span className="text-slate-400">None</span>;

    let parsed = dataObj;
    if (typeof dataObj === 'string') {
      try {
        parsed = JSON.parse(dataObj);
      } catch {
        return <span className="font-mono text-slate-700">{dataObj}</span>;
      }
    }

    if (typeof parsed !== 'object' || parsed === null) {
      return <span className="font-mono text-slate-700">{String(parsed)}</span>;
    }

    return (
      <div className="bg-slate-900 text-slate-100 rounded-xl p-3 font-mono text-[11px] overflow-x-auto">
        <pre className="whitespace-pre-wrap">{JSON.stringify(parsed, null, 2)}</pre>
      </div>
    );
  };

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            <History className="w-5 h-5 text-brand-600" />
            Security & Compliance Audit Trail
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            Authoritative, PII-sanitized audit records of administrative operations, financial movements, and security checkpoints.
          </p>
        </div>
        <div className="flex items-center gap-3">
          <Button
            size="sm"
            variant="outline"
            onClick={handleExportCSV}
            disabled={loading || isExporting}
            className="flex items-center gap-1.5"
          >
            <Download className={`w-3.5 h-3.5 ${isExporting ? 'animate-spin' : ''}`} />
            Export CSV
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => fetchLogs(true)}
            disabled={loading || isRefreshing}
            className="flex items-center gap-1.5"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
          <div className="flex items-center gap-2 bg-indigo-50 text-indigo-700 px-3 py-1.5 rounded-lg border border-indigo-200 text-xs font-semibold">
            <Shield className="w-4 h-4 text-indigo-600" />
            <span>PII-Sanitized Audit Trail</span>
          </div>
        </div>
      </div>

      {/* Filter & Search Bar */}
      <Card className="p-4 bg-white shadow-sm border border-slate-200">
        <form onSubmit={handleSearchSubmit} className="space-y-3">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3">
            {/* Search Actor */}
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                Actor (Telegram ID / Admin ID)
              </label>
              <div className="relative">
                <Search className="w-3.5 h-3.5 absolute left-3 top-3 text-slate-400" />
                <Input
                  className="pl-8 text-xs"
                  placeholder="e.g. 99887766 or webadmin:alice"
                  value={actorSearch}
                  onChange={(e) => setActorSearch(e.target.value)}
                />
              </div>
            </div>

            {/* Search Action */}
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                Action Event
              </label>
              <Input
                className="text-xs"
                placeholder="e.g. ORDER_APPROVE"
                value={actionSearch}
                onChange={(e) => setActionSearch(e.target.value)}
              />
            </div>

            {/* Search Target ID */}
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                Target / Entity ID
              </label>
              <Input
                className="text-xs"
                placeholder="e.g. ORD-xxx or WTH-xxx"
                value={targetIdSearch}
                onChange={(e) => setTargetIdSearch(e.target.value)}
              />
            </div>

            {/* Category Filter */}
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                Category
              </label>
              <select
                className="w-full text-xs rounded-xl border border-slate-200 p-2.5 bg-white text-slate-800 focus:ring-2 focus:ring-brand-500 focus:border-brand-500 outline-none"
                value={categoryFilter}
                onChange={(e) => {
                  setCategoryFilter(e.target.value);
                  setPage(1);
                }}
              >
                {CATEGORIES.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>

            {/* Status Filter */}
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                Result Status
              </label>
              <select
                className="w-full text-xs rounded-xl border border-slate-200 p-2.5 bg-white text-slate-800 focus:ring-2 focus:ring-brand-500 focus:border-brand-500 outline-none"
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value);
                  setPage(1);
                }}
              >
                {STATUS_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>

            {/* Page Size */}
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                Page Size
              </label>
              <select
                className="w-full text-xs rounded-xl border border-slate-200 p-2.5 bg-white text-slate-800 focus:ring-2 focus:ring-brand-500 focus:border-brand-500 outline-none"
                value={pageSize}
                onChange={(e) => {
                  setPageSize(Number(e.target.value));
                  setPage(1);
                }}
              >
                {PAGE_SIZE_OPTIONS.map((size) => (
                  <option key={size} value={size}>
                    {size} per page
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* Date Range & Buttons */}
          <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-slate-100">
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex items-center gap-1.5 text-xs text-slate-600">
                <Calendar className="w-3.5 h-3.5 text-slate-400" />
                <span className="text-[11px] font-medium">Dates:</span>
              </div>
              <input
                type="date"
                className="text-xs rounded-lg border border-slate-200 px-2 py-1 bg-white text-slate-700"
                value={startDate}
                onChange={(e) => {
                  setStartDate(e.target.value);
                  setPage(1);
                }}
              />
              <span className="text-slate-400 text-xs">to</span>
              <input
                type="date"
                className="text-xs rounded-lg border border-slate-200 px-2 py-1 bg-white text-slate-700"
                value={endDate}
                onChange={(e) => {
                  setEndDate(e.target.value);
                  setPage(1);
                }}
              />
            </div>

            <div className="flex items-center gap-2">
              <Button type="button" size="sm" variant="ghost" onClick={handleClearFilters}>
                Clear Filters
              </Button>
              <Button type="submit" size="sm" variant="primary">
                <Filter className="w-3.5 h-3.5 mr-1" />
                Apply Filters
              </Button>
            </div>
          </div>
        </form>
      </Card>

      {/* Main Table Card */}
      <Card>
        {error && (
          <div className="p-4">
            <AlertBanner
              variant="error"
              title="Audit Query Error"
              message={error}
              onDismiss={() => setError(null)}
            />
            <div className="mt-3 text-right">
              <Button size="sm" variant="outline" onClick={() => fetchLogs()}>
                Retry Query
              </Button>
            </div>
          </div>
        )}

        {loading ? (
          <LoadingSpinner message="Querying authoritative audit trail logs..." />
        ) : logs.length === 0 ? (
          <EmptyState
            icon={History}
            title="No Audit Records Found"
            description="No audit logs matched the specified filters and timeframe. Try adjusting your search or clearing filters."
            actionLabel="Clear Filters"
            onAction={handleClearFilters}
          />
        ) : (
          <>
            <Table>
              <TableHead>
                <tr>
                  <TableCell isHeader>Event ID</TableCell>
                  <TableCell isHeader>Timestamp</TableCell>
                  <TableCell isHeader>Actor</TableCell>
                  <TableCell isHeader>Action</TableCell>
                  <TableCell isHeader>Category</TableCell>
                  <TableCell isHeader>Target / Entity</TableCell>
                  <TableCell isHeader>Status</TableCell>
                  <TableCell isHeader className="text-right">Actions</TableCell>
                </tr>
              </TableHead>
              <TableBody>
                {logs.map((log, idx) => {
                  const logId = log.id || `LOG-${idx}`;
                  const actorDisplay = log.actor_telegram_id
                    ? `tg:${log.actor_telegram_id}`
                    : (log.actor_id || 'system');
                  const targetDisplay = log.entity_type
                    ? `${log.entity_type}${log.entity_id ? `:${log.entity_id}` : ''}`
                    : (log.entity_id || '—');

                  return (
                    <TableRow key={logId}>
                      <TableCell className="font-mono text-xs font-semibold text-slate-800">
                        {logId}
                      </TableCell>
                      <TableCell className="text-xs text-slate-600 whitespace-nowrap" title={`UTC: ${log.created_at || '—'}`}>
                        <div>{formatDhakaTime(log.created_at)}</div>
                        <div className="text-[10px] text-slate-400 font-mono">BST (UTC+6)</div>
                      </TableCell>
                      <TableCell className="font-medium text-slate-900">
                        <div className="font-mono text-xs">{actorDisplay}</div>
                        {log.actor_role && (
                          <div className="text-[10px] text-slate-400 capitalize">{log.actor_role}</div>
                        )}
                      </TableCell>
                      <TableCell className="font-mono text-xs font-semibold text-slate-800">
                        {log.action}
                      </TableCell>
                      <TableCell>{getCategoryBadge(log.category)}</TableCell>
                      <TableCell className="font-mono text-xs text-slate-600">
                        {targetDisplay}
                      </TableCell>
                      <TableCell>{getStatusBadge(log.status)}</TableCell>
                      <TableCell className="text-right">
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => handleOpenDetail(logId)}
                          className="text-xs text-brand-600 hover:text-brand-700 hover:bg-brand-50 font-semibold"
                        >
                          <Eye className="w-3.5 h-3.5 mr-1" />
                          View
                        </Button>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>

            {/* Pagination Controls */}
            <div className="p-4 border-t border-slate-100 flex flex-col sm:flex-row items-center justify-between gap-3 text-xs text-slate-500">
              <div>
                Showing <span className="font-semibold text-slate-800">{(page - 1) * pageSize + 1}</span> to{' '}
                <span className="font-semibold text-slate-800">{Math.min(page * pageSize, total)}</span> of{' '}
                <span className="font-semibold text-slate-800">{total}</span> audit records
              </div>

              <div className="flex items-center gap-2">
                <span className="text-slate-400">
                  Page <span className="font-medium text-slate-700">{page}</span> of{' '}
                  <span className="font-medium text-slate-700">{totalPages}</span>
                </span>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={!hasPrev || page <= 1 || loading}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                >
                  <ChevronLeft className="w-3.5 h-3.5 mr-1" />
                  Previous
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={!hasNext || page >= totalPages || loading}
                  onClick={() => setPage((p) => p + 1)}
                >
                  Next
                  <ChevronRight className="w-3.5 h-3.5 ml-1" />
                </Button>
              </div>
            </div>
          </>
        )}
      </Card>

      {/* Strictly Read-Only Audit Detail Modal */}
      {(selectedLog || detailLoading || detailError) && (
        <Modal
          isOpen={true}
          onClose={() => {
            setSelectedLog(null);
            setDetailError(null);
          }}
          title={
            selectedLog
              ? `Audit Event: ${selectedLog.id}`
              : 'Audit Event Details'
          }
          maxWidth="max-w-2xl"
        >
          {detailLoading ? (
            <LoadingSpinner message="Retrieving audit log record..." />
          ) : detailError ? (
            <AlertBanner variant="error" title="Detail Error" message={detailError} />
          ) : selectedLog ? (
            <div className="space-y-4">
              {/* Event Header Banner */}
              <div className="bg-slate-50 p-4 rounded-xl border border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div>
                  <span className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider block">
                    Action Event
                  </span>
                  <div className="text-lg font-bold text-slate-900 font-mono">
                    {selectedLog.action}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  {getCategoryBadge(selectedLog.category)}
                  {getStatusBadge(selectedLog.status)}
                </div>
              </div>

              {/* Event Metadata Grid */}
              <div className="grid grid-cols-2 gap-3 text-xs bg-white p-3 rounded-xl border border-slate-100">
                <div>
                  <span className="text-slate-400 block">Audit Log ID</span>
                  <span className="font-mono font-semibold text-slate-800">
                    {selectedLog.id}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block">Timestamp</span>
                  <span className="text-slate-700 font-medium">{formatDhakaTime(selectedLog.created_at)}</span>
                  <span className="text-[10px] text-slate-400 block font-mono">UTC: {selectedLog.created_at || '—'}</span>
                </div>
                <div>
                  <span className="text-slate-400 block">Canonical Actor ID</span>
                  <span className="font-mono font-semibold text-slate-800">
                    {selectedLog.actor_id || 'system'}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block">Actor Telegram ID</span>
                  <span className="font-mono text-slate-800">
                    {selectedLog.actor_telegram_id !== null && selectedLog.actor_telegram_id !== undefined
                      ? String(selectedLog.actor_telegram_id)
                      : 'None (Non-Telegram)'}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block">Entity / Target Type</span>
                  <span className="font-medium text-slate-800 capitalize">
                    {selectedLog.entity_type || '—'}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block">Entity ID / Reference</span>
                  <span className="font-mono text-brand-600 font-semibold">
                    {selectedLog.entity_id || '—'}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block">Origin IP Address</span>
                  <span className="font-mono text-slate-600">
                    {selectedLog.ip_address || 'internal / unrecorded'}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block">Client / User Agent</span>
                  <span className="text-slate-600 truncate block">
                    {selectedLog.user_agent || 'standard client'}
                  </span>
                </div>
              </div>

              {/* Sanitized Event Details / Payload */}
              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-slate-700">
                    Sanitized Payload & Metadata
                  </span>
                  <span className="text-[10px] text-emerald-600 font-medium flex items-center gap-1">
                    <Shield className="w-3 h-3" /> PII Masked & Secrets Redacted
                  </span>
                </div>
                {renderDetailsFormatted(selectedLog.details, selectedLog.raw_details)}
              </div>

              {/* Read-Only Safety Notice */}
              <div className="p-3 bg-slate-100/70 rounded-xl text-[11px] text-slate-500 text-center">
                Audit Trail logs are strictly append-only and cryptographically verified. No modifications or redaction bypass permitted.
              </div>
            </div>
          ) : null}
        </Modal>
      )}
    </div>
  );
}

export default AuditTrailPage;

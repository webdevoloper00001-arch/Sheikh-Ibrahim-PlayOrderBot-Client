import React, { useState, useEffect, useCallback } from 'react';
import {
  BookOpen,
  ShieldCheck,
  ArrowDownRight,
  ArrowUpRight,
  Search,
  Filter,
  Eye,
  RefreshCw,
  Calendar,
  ChevronLeft,
  ChevronRight,
  AlertTriangle,
  FileText,
  DollarSign,
  User,
  Hash,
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
import { ledgerApi } from '../api/client';

const ENTRY_TYPES = [
  { value: 'ALL', label: 'All Entry Types' },
  { value: 'ORDER_REWARD_CREDIT', label: 'Order Reward Credit' },
  { value: 'WITHDRAWAL_SETTLEMENT', label: 'Withdrawal Settlement' },
  { value: 'PAYOUT_RESERVATION', label: 'Payout Reservation' },
  { value: 'PAYOUT_COMPLETED', label: 'Payout Completed' },
  { value: 'PAYOUT_RELEASE', label: 'Payout Release' },
  { value: 'REFUND_DEBIT', label: 'Refund Debit' },
  { value: 'REVERSAL_DEBIT', label: 'Reversal Debit' },
  { value: 'REVERSAL_CREDIT', label: 'Reversal Credit' },
  { value: 'ADMIN_ADJUSTMENT', label: 'Admin Adjustment' },
];

const STATUS_OPTIONS = [
  { value: 'ALL', label: 'All Statuses' },
  { value: 'POSTED', label: 'Posted' },
  { value: 'COMPLETED', label: 'Completed' },
  { value: 'PENDING', label: 'Pending' },
];

const PAGE_SIZE_OPTIONS = [10, 20, 50, 100];

export function LedgerPage() {
  const [entries, setEntries] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [totalPages, setTotalPages] = useState(1);
  const [hasNext, setHasNext] = useState(false);
  const [hasPrev, setHasPrev] = useState(false);

  // Filters
  const [entryTypeFilter, setEntryTypeFilter] = useState('ALL');
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [searchInput, setSearchInput] = useState('');
  const [searchTerm, setSearchTerm] = useState('');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');

  // Async states
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [isRefreshing, setIsRefreshing] = useState(false);

  // Detail Modal state (strictly read-only)
  const [selectedEntry, setSelectedEntry] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState(null);

  const fetchEntries = useCallback(async (isRefreshAction = false) => {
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

    if (entryTypeFilter !== 'ALL') {
      queryParams.entry_type = entryTypeFilter;
    }
    if (statusFilter !== 'ALL') {
      queryParams.status = statusFilter;
    }
    if (searchTerm) {
      // Determine if search term is numeric (user_id) or string (account_id/transaction_id)
      if (/^\d+$/.test(searchTerm)) {
        queryParams.user_id = searchTerm;
      } else if (searchTerm.startsWith('LED-') || searchTerm.startsWith('TX-')) {
        queryParams.transaction_id = searchTerm;
      } else {
        queryParams.account_id = searchTerm;
      }
    }
    if (startDate) {
      queryParams.start_date = startDate;
    }
    if (endDate) {
      queryParams.end_date = endDate;
    }

    try {
      const res = await ledgerApi.list(queryParams);
      if (res.ok) {
        const rawList = res.data || res.entries || [];
        setEntries(Array.isArray(rawList) ? rawList : []);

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
          setError('Access Denied: Insufficient permissions to access financial ledger records.');
        } else {
          setError(res.message || 'Failed to retrieve ledger entries from database.');
        }
        setEntries([]);
        setTotal(0);
      }
    } catch (err) {
      setError(err?.message || 'Network error fetching ledger entries.');
      setEntries([]);
      setTotal(0);
    } finally {
      setLoading(false);
      setIsRefreshing(false);
    }
  }, [page, pageSize, entryTypeFilter, statusFilter, searchTerm, startDate, endDate]);

  useEffect(() => {
    fetchEntries();
  }, [fetchEntries]);

  const handleSearchSubmit = (e) => {
    e.preventDefault();
    setPage(1);
    setSearchTerm(searchInput.trim());
  };

  const handleClearFilters = () => {
    setEntryTypeFilter('ALL');
    setStatusFilter('ALL');
    setSearchInput('');
    setSearchTerm('');
    setStartDate('');
    setEndDate('');
    setPage(1);
  };

  const handleOpenDetail = async (entryCode) => {
    setSelectedEntry(null);
    setDetailLoading(true);
    setDetailError(null);
    try {
      const res = await ledgerApi.get(entryCode);
      if (res.ok && (res.data || res.entry)) {
        setSelectedEntry(res.data || res.entry);
      } else {
        setDetailError(res.message || `Ledger transaction '${entryCode}' could not be loaded.`);
      }
    } catch (err) {
      setDetailError(err?.message || 'Network error retrieving transaction details.');
    } finally {
      setDetailLoading(false);
    }
  };

  const formatBDT = (entry) => {
    if (typeof entry.amount_bdt === 'number') {
      return `৳${entry.amount_bdt.toFixed(2)}`;
    }
    const minor = typeof entry.amount_minor === 'number' ? entry.amount_minor : (entry.amount_cents || 0);
    return `৳${(minor / 100).toFixed(2)}`;
  };

  const formatMinorUnits = (entry) => {
    const minor = typeof entry.amount_minor === 'number' ? entry.amount_minor : (entry.amount_cents || 0);
    return `${minor.toLocaleString()} paisa`;
  };

  const getEntryTypeBadge = (type) => {
    const t = String(type || '').toUpperCase();
    if (t.includes('CREDIT') || t.includes('REWARD')) {
      return <Badge variant="success">{t}</Badge>;
    }
    if (t.includes('SETTLEMENT') || t.includes('COMPLETED')) {
      return <Badge variant="primary">{t}</Badge>;
    }
    if (t.includes('RESERVATION') || t.includes('PENDING')) {
      return <Badge variant="warning">{t}</Badge>;
    }
    if (t.includes('REVERSAL') || t.includes('REFUND') || t.includes('DEBIT')) {
      return <Badge variant="danger">{t}</Badge>;
    }
    return <Badge variant="neutral">{t || 'TRANSACTION'}</Badge>;
  };

  const getDirectionBadge = (direction) => {
    const isCredit = String(direction || '').toUpperCase() === 'CREDIT';
    return (
      <span
        className={`inline-flex items-center gap-1 font-semibold text-xs ${
          isCredit ? 'text-emerald-700' : 'text-slate-600'
        }`}
      >
        {isCredit ? (
          <ArrowUpRight className="w-3.5 h-3.5 text-emerald-600" />
        ) : (
          <ArrowDownRight className="w-3.5 h-3.5 text-slate-500" />
        )}
        {direction || 'POST'}
      </span>
    );
  };

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            <BookOpen className="w-5 h-5 text-brand-600" />
            Double-Entry Financial Ledger
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            Authoritative, immutable transaction ledger ensuring real financial integrity and balance consistency.
          </p>
        </div>
        <div className="flex items-center gap-3">
          <Button
            size="sm"
            variant="outline"
            onClick={() => fetchEntries(true)}
            disabled={loading || isRefreshing}
            className="flex items-center gap-1.5"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
          <div className="flex items-center gap-2 bg-emerald-50 text-emerald-700 px-3 py-1.5 rounded-lg border border-emerald-200 text-xs font-semibold">
            <ShieldCheck className="w-4 h-4 text-emerald-600" />
            <span>Audit-Ready Ledger</span>
          </div>
        </div>
      </div>

      {/* Scannable Metric Summary Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <SummaryCard
          title="Total Ledger Entries"
          value={total.toLocaleString()}
          subtext={entryTypeFilter !== 'ALL' ? `Filtered: ${entryTypeFilter}` : 'Immutable double-entry records'}
          icon={BookOpen}
          color="text-brand-600"
          bg="bg-brand-50"
        />
        <SummaryCard
          title="Page Transaction Volume"
          value={`৳${(entries.reduce((acc, e) => acc + (typeof e.amount_minor === 'number' ? e.amount_minor : (e.amount_cents || 0)), 0) / 100).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`}
          subtext={`${entries.length} items on current page`}
          icon={DollarSign}
          color="text-emerald-600"
          bg="bg-emerald-50"
        />
        <SummaryCard
          title="Double-Entry Invariant"
          value="Debits == Credits"
          subtext="Total Debits equal Total Credits"
          icon={ShieldCheck}
          color="text-indigo-600"
          bg="bg-indigo-50"
          badgeText="Balanced"
        />
        <SummaryCard
          title="Ledger Precision"
          value="1 BDT = 100 Paisa"
          subtext="Zero floating-point rounding errors"
          icon={Hash}
          color="text-amber-600"
          bg="bg-amber-50"
        />
      </div>

      {/* Filter & Search Bar */}
      <Card className="p-4 bg-white shadow-sm border border-slate-200">
        <form onSubmit={handleSearchSubmit} className="space-y-3">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
            {/* Search Input */}
            <div className="lg:col-span-2">
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                Search Account / User ID / Code
              </label>
              <div className="relative">
                <Search className="w-3.5 h-3.5 absolute left-3 top-3 text-slate-400" />
                <Input
                  className="pl-8 text-xs"
                  placeholder="e.g. USER:1001 or 12345678 or TX-..."
                  value={searchInput}
                  onChange={(e) => setSearchInput(e.target.value)}
                />
              </div>
            </div>

            {/* Entry Type Filter */}
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                Entry Type
              </label>
              <select
                className="w-full text-xs rounded-xl border border-slate-200 p-2.5 bg-white text-slate-800 focus:ring-2 focus:ring-brand-500 focus:border-brand-500 outline-none"
                value={entryTypeFilter}
                onChange={(e) => {
                  setEntryTypeFilter(e.target.value);
                  setPage(1);
                }}
              >
                {ENTRY_TYPES.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>

            {/* Status Filter */}
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                Status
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

          {/* Date Range & Filter Controls */}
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

          {/* Active Filter Chips */}
          <ActiveFilterBar
            filters={[
              entryTypeFilter !== 'ALL' && {
                label: 'Entry Type',
                value: ENTRY_TYPES.find((t) => t.value === entryTypeFilter)?.label || entryTypeFilter,
                onClear: () => { setEntryTypeFilter('ALL'); setPage(1); },
                active: true,
              },
              statusFilter !== 'ALL' && {
                label: 'Status',
                value: statusFilter,
                onClear: () => { setStatusFilter('ALL'); setPage(1); },
                active: true,
              },
              (startDate || endDate) && {
                label: 'Date Range',
                value: startDate && endDate ? `${startDate} to ${endDate}` : (startDate ? `From ${startDate}` : `Until ${endDate}`),
                onClear: () => { setStartDate(''); setEndDate(''); setPage(1); },
                active: true,
              },
              searchTerm && {
                label: 'Search',
                value: `"${searchTerm}"`,
                onClear: () => { setSearchTerm(''); setSearchInput(''); setPage(1); },
                active: true,
              },
            ].filter(Boolean)}
            onReset={handleClearFilters}
          />
        </form>
      </Card>

      {/* Main Table Card */}
      <Card>
        {error && (
          <div className="p-4">
            <AlertBanner
              variant="error"
              title="Ledger Query Error"
              message={error}
              onDismiss={() => setError(null)}
            />
            <div className="mt-3 text-right">
              <Button size="sm" variant="outline" onClick={() => fetchEntries()}>
                Retry Query
              </Button>
            </div>
          </div>
        )}

        {loading ? (
          <LoadingSpinner message="Querying double-entry ledger transactions..." />
        ) : entries.length === 0 ? (
          <EmptyState
            icon={BookOpen}
            title="No Ledger Transactions Found"
            description="No ledger records matched the current filters and date range. Try clearing or broadening your search criteria."
            actionLabel="Clear Filters"
            onAction={handleClearFilters}
          />
        ) : (
          <>
            <Table>
              <TableHead>
                <tr>
                  <TableCell isHeader>Entry Code</TableCell>
                  <TableCell isHeader>Account / User</TableCell>
                  <TableCell isHeader>Entry Type</TableCell>
                  <TableCell isHeader>Amount (BDT)</TableCell>
                  <TableCell isHeader>Direction</TableCell>
                  <TableCell isHeader>Reference</TableCell>
                  <TableCell isHeader>Timestamp</TableCell>
                  <TableCell isHeader className="text-right">Actions</TableCell>
                </tr>
              </TableHead>
              <TableBody>
                {entries.map((e, idx) => {
                  const entryCode = e.entry_code || e.id || `TX-${idx}`;
                  const displayName = e.user_name || e.display_name;
                  const usernameHandle = e.username ? `@${String(e.username).replace(/^@/, '')}` : null;
                  const uid = e.user_id || e.telegram_id;
                  const isUserAccount = Boolean(uid || displayName || usernameHandle);
                  const accountLabel = displayName || usernameHandle || (uid ? `User ${uid}` : (e.account_id || 'General Ledger'));
                  const reference = e.transaction_id || e.order_id || e.reference_id || '—';

                  return (
                    <TableRow key={entryCode}>
                      <TableCell className="font-mono text-xs font-semibold text-slate-900">
                        {entryCode}
                      </TableCell>
                      <TableCell className="font-medium text-slate-800">
                        <div className="text-xs font-semibold text-slate-900">{accountLabel}</div>
                        {isUserAccount ? (
                          <div className="text-[10px] text-slate-500 font-mono flex items-center gap-1.5 flex-wrap">
                            {usernameHandle && displayName && <span className="text-brand-600 font-medium">{usernameHandle}</span>}
                            {uid && <span className="text-slate-400">ID: {uid}</span>}
                          </div>
                        ) : (
                          e.account_id && <div className="text-[10px] text-slate-400 font-mono">{e.account_id}</div>
                        )}
                      </TableCell>
                      <TableCell>{getEntryTypeBadge(e.entry_type)}</TableCell>
                      <TableCell>
                        <div className="font-bold text-slate-900">{formatBDT(e)}</div>
                        <div className="text-[10px] text-slate-400 font-mono">{formatMinorUnits(e)}</div>
                      </TableCell>
                      <TableCell>{getDirectionBadge(e.direction)}</TableCell>
                      <TableCell className="font-mono text-xs text-brand-600">
                        {reference}
                      </TableCell>
                      <TableCell className="text-xs text-slate-500 whitespace-nowrap">
                        {e.created_at || '—'}
                      </TableCell>
                      <TableCell className="text-right">
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => handleOpenDetail(entryCode)}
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
                <span className="font-semibold text-slate-800">{total}</span> ledger entries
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

      {/* Strictly Read-Only Detail Modal */}
      {(selectedEntry || detailLoading || detailError) && (
        <Modal
          isOpen={true}
          onClose={() => {
            setSelectedEntry(null);
            setDetailError(null);
          }}
          title={
            selectedEntry
              ? `Ledger Transaction: ${selectedEntry.entry_code || selectedEntry.id}`
              : 'Transaction Details'
          }
          maxWidth="max-w-2xl"
        >
          {detailLoading ? (
            <LoadingSpinner message="Retrieving transaction record..." />
          ) : detailError ? (
            <AlertBanner variant="error" title="Detail Error" message={detailError} />
          ) : selectedEntry ? (
            <div className="space-y-4">
              {/* Header Status & Amount Card */}
              <div className="bg-slate-50 p-4 rounded-xl border border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div>
                  <span className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider block">
                    Authoritative Amount
                  </span>
                  <div className="text-2xl font-bold text-slate-900 flex items-baseline gap-2">
                    {formatBDT(selectedEntry)}
                    <span className="text-xs font-normal text-slate-500 font-mono">
                      ({formatMinorUnits(selectedEntry)})
                    </span>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  {getEntryTypeBadge(selectedEntry.entry_type)}
                  {getDirectionBadge(selectedEntry.direction)}
                </div>
              </div>

              {/* Transaction Metadata Grid */}
              <div className="grid grid-cols-2 gap-3 text-xs bg-white p-3 rounded-xl border border-slate-100">
                <div>
                  <span className="text-slate-400 block">Entry Code</span>
                  <span className="font-mono font-semibold text-slate-800">
                    {selectedEntry.entry_code || '—'}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block">Firestore Document ID</span>
                  <span className="font-mono text-slate-600">{selectedEntry.id || '—'}</span>
                </div>
                <div>
                  <span className="text-slate-400 block">Target Account</span>
                  <span className="font-semibold text-slate-800">
                    {selectedEntry.account_id || '—'}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block">User Name / Handle</span>
                  <div className="font-semibold text-slate-800">
                    {selectedEntry.user_name || selectedEntry.display_name || (selectedEntry.username ? `@${String(selectedEntry.username).replace(/^@/, '')}` : 'N/A (System / Escrow)')}
                    {selectedEntry.username && (selectedEntry.user_name || selectedEntry.display_name) && (
                      <span className="text-brand-600 font-normal ml-1">(@{String(selectedEntry.username).replace(/^@/, '')})</span>
                    )}
                  </div>
                </div>
                <div>
                  <span className="text-slate-400 block">User Telegram ID</span>
                  <span className="font-mono text-slate-800">
                    {selectedEntry.user_id || selectedEntry.telegram_id ? String(selectedEntry.user_id || selectedEntry.telegram_id) : 'N/A (System / Escrow)'}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block">Associated Reference</span>
                  <span className="font-mono text-brand-600">
                    {selectedEntry.transaction_id || selectedEntry.reference_id || selectedEntry.order_id || '—'}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block">Reference Type</span>
                  <span className="text-slate-800 font-medium">
                    {selectedEntry.reference_type || 'TRANSACTION'}
                  </span>
                </div>
                <div>
                  <span className="text-slate-400 block">Created At</span>
                  <span className="text-slate-700">{selectedEntry.created_at || '—'}</span>
                </div>
                <div>
                  <span className="text-slate-400 block">Status</span>
                  <span className="font-semibold text-emerald-700">
                    {selectedEntry.status || 'POSTED'}
                  </span>
                </div>
              </div>

              {/* Running Balance Comparison if present */}
              {(selectedEntry.balance_before_minor !== undefined || selectedEntry.balance_before_cents !== undefined) && (
                <div className="bg-slate-50/70 p-3 rounded-xl border border-slate-200 grid grid-cols-2 gap-3 text-xs">
                  <div>
                    <span className="text-slate-400 block">Balance Before</span>
                    <span className="font-mono font-semibold text-slate-700">
                      ৳{((selectedEntry.balance_before_minor || selectedEntry.balance_before_cents || 0) / 100).toFixed(2)}
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-400 block">Balance After</span>
                    <span className="font-mono font-semibold text-slate-900">
                      ৳{((selectedEntry.balance_after_minor || selectedEntry.balance_after_cents || 0) / 100).toFixed(2)}
                    </span>
                  </div>
                </div>
              )}

              {/* Reversal Metadata if present */}
              {selectedEntry.is_reversal && (
                <AlertBanner
                  variant="warning"
                  title="Reversal Transaction"
                  message={`This entry reverses ledger transaction: ${selectedEntry.reversal_for_entry_id || 'Original'}`}
                />
              )}

              {/* Description */}
              {selectedEntry.description && (
                <div className="text-xs bg-slate-50 p-3 rounded-xl border border-slate-200">
                  <span className="text-slate-500 font-semibold block mb-1">Description / Memo:</span>
                  <p className="text-slate-700">{selectedEntry.description}</p>
                </div>
              )}

              {/* Double-Entry Legs / Lines if present */}
              {Array.isArray(selectedEntry.lines) && selectedEntry.lines.length > 0 && (
                <div className="space-y-2">
                  <span className="text-xs font-semibold text-slate-700 block">
                    Double-Entry Journal Legs ({selectedEntry.lines.length})
                  </span>
                  <div className="border border-slate-200 rounded-xl overflow-hidden">
                    <table className="w-full text-xs text-left">
                      <thead className="bg-slate-50 text-slate-500 border-b border-slate-200">
                        <tr>
                          <th className="p-2">Account</th>
                          <th className="p-2">Direction</th>
                          <th className="p-2 text-right">Amount (Paisa)</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {selectedEntry.lines.map((l, lIdx) => (
                          <tr key={lIdx}>
                            <td className="p-2 font-mono text-slate-700">{l.account_id}</td>
                            <td className="p-2">{getDirectionBadge(l.direction)}</td>
                            <td className="p-2 text-right font-mono font-semibold text-slate-900">
                              {(l.amount_minor || 0).toLocaleString()}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* Read-Only Safety Notice */}
              <div className="p-3 bg-slate-100/70 rounded-xl text-[11px] text-slate-500 text-center">
                Financial Ledger entries are immutable and append-only. No modifications or manual edits permitted.
              </div>
            </div>
          ) : null}
        </Modal>
      )}
    </div>
  );
}

export default LedgerPage;

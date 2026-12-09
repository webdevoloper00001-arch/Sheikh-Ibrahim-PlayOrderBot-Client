import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  Search,
  UserCheck,
  Shield,
  Ban,
  RefreshCw,
  Wallet,
  Clock,
  ShoppingCart,
  ChevronLeft,
  ChevronRight,
  UserX,
  FileText,
  ArrowUpDown,
  ArrowUp,
  ArrowDown,
  Users,
  X,
} from 'lucide-react';
import { Card } from '../components/common/Card';
import { Table, TableHead, TableBody, TableRow, TableCell } from '../components/common/Table';
import { Badge } from '../components/common/Badge';
import { Input } from '../components/common/Input';
import { Button } from '../components/common/Button';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { EmptyState } from '../components/common/EmptyState';
import { AlertBanner } from '../components/common/AlertBanner';
import { SummaryCard } from '../components/common/SummaryCard';
import { ActiveFilterBar } from '../components/common/ActiveFilterBar';
import { UserInspectionDrawer } from '../components/UserInspectionDrawer';
import { usersApi } from '../api/client';

const STATUS_TABS = [
  { key: 'ALL', label: 'All Users' },
  { key: 'ACTIVE', label: 'Active' },
  { key: 'SUSPENDED', label: 'Suspended' },
  { key: 'BLOCKED', label: 'Blocked' },
];

export function UsersPage() {
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [searchInput, setSearchInput] = useState('');
  const [searchTerm, setSearchTerm] = useState('');
  const [sortBy, setSortBy] = useState('balance_minor');
  const [sortDir, setSortDir] = useState('desc');

  const [users, setUsers] = useState([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [stats, setStats] = useState({
    total: 0,
    active: 0,
    suspended: 0,
    blocked: 0,
    total_available_bdt: 0,
  });
  const limit = 20;

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [actionSuccess, setActionSuccess] = useState(null);

  // User Inspection Drawer State (Phase 3, Milestone 3.3)
  const [selectedUserId, setSelectedUserId] = useState(null);
  const [isDrawerOpen, setIsDrawerOpen] = useState(false);

  const requestIdRef = useRef(0);
  const abortControllerRef = useRef(null);

  const fetchUsers = useCallback(async () => {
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
            usersApi.list({
              status: statusFilter,
              search: searchTerm,
              sort_by: sortBy,
              sort_dir: sortDir,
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
        const rawUsers = Array.isArray(res.users) ? res.users : [];
        const seenIds = new Set();
        const uniqueUsers = [];
        for (const u of rawUsers) {
          const id = u.user_id ?? u.telegram_id ?? u.id;
          if (!id || !seenIds.has(id)) {
            if (id) seenIds.add(id);
            uniqueUsers.push(u);
          }
        }
        setUsers(uniqueUsers);
        const resolvedTotal = typeof res.total === 'number' ? res.total : 0;
        setTotal(resolvedTotal);

        if (res.stats) {
          setStats(res.stats);
        } else {
          setStats({
            total: resolvedTotal,
            active: uniqueUsers.filter((u) => (u.account_status || u.status || 'ACTIVE') === 'ACTIVE').length,
            suspended: uniqueUsers.filter((u) => (u.account_status || u.status) === 'SUSPENDED').length,
            blocked: uniqueUsers.filter((u) => (u.account_status || u.status) === 'BLOCKED' || u.is_blocked).length,
            total_available_bdt: uniqueUsers.reduce((acc, u) => acc + (typeof u.available_bdt === 'number' ? u.available_bdt : ((u.balance_minor || 0) / 100)), 0),
          });
        }
      } else {
        setError(res.message || 'Failed to retrieve users.');
      }
    } catch (err) {
      if (err?.name === 'AbortError' || controller.signal.aborted || reqId !== requestIdRef.current) {
        return;
      }
      setError(err?.message || 'Error querying users from database.');
    } finally {
      if (reqId === requestIdRef.current) {
        setLoading(false);
      }
    }
  }, [statusFilter, searchTerm, sortBy, sortDir, offset]);

  useEffect(() => {
    fetchUsers();
    const onFocusOrVisible = () => {
      if (document.visibilityState === 'visible') {
        fetchUsers();
      }
    };
    window.addEventListener('focus', onFocusOrVisible);
    document.addEventListener('visibilitychange', onFocusOrVisible);
    const intervalId = setInterval(() => {
      if (document.visibilityState === 'visible') {
        fetchUsers();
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
  }, [fetchUsers]);

  const handleSearchSubmit = (e) => {
    e.preventDefault();
    setOffset(0);
    setSearchTerm(searchInput.trim());
  };

  const handleSort = (field) => {
    if (sortBy === field) {
      setSortDir((prev) => (prev === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortBy(field);
      setSortDir(field === 'status' ? 'asc' : 'desc');
    }
    setOffset(0);
  };

  const renderSortIcon = (field) => {
    if (sortBy !== field) {
      return <ArrowUpDown className="w-3 h-3 text-slate-400" />;
    }
    return sortDir === 'asc'
      ? <ArrowUp className="w-3.5 h-3.5 text-brand-600 font-bold" />
      : <ArrowDown className="w-3.5 h-3.5 text-brand-600 font-bold" />;
  };

  const handleOpenUser = (userId) => {
    setSelectedUserId(userId);
    setIsDrawerOpen(true);
  };

  const handleCloseDrawer = () => {
    setIsDrawerOpen(false);
  };

  const getStatusBadge = (status) => {
    switch (status) {
      case 'ACTIVE':
        return <Badge variant="success" dot>Active</Badge>;
      case 'SUSPENDED':
        return <Badge variant="warning" dot>Suspended</Badge>;
      case 'BLOCKED':
        return <Badge variant="danger" dot>Blocked</Badge>;
      default:
        return <Badge variant="neutral">{status}</Badge>;
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight">User Directory</h2>
          <p className="text-xs text-slate-500 mt-1">
            Server-side search, user balances, role-based inspection drawer, and double-entry transaction ledgers.
          </p>
        </div>
        <Button size="sm" variant="outline" onClick={fetchUsers} disabled={loading}>
          <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </Button>
      </div>

      {actionSuccess && (
        <AlertBanner
          variant="success"
          title="Operation Succeeded"
          message={actionSuccess}
          onDismiss={() => setActionSuccess(null)}
        />
      )}

      {error && (
        <AlertBanner
          variant="error"
          title="Users Query Notice"
          message={error}
          onDismiss={() => setError(null)}
        />
      )}

      {/* Scannable Metric Summary Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <SummaryCard
          title="Total Users"
          value={total.toLocaleString()}
          subtext={
            statusFilter !== 'ALL'
              ? `Filtered by ${statusFilter}`
              : 'Registered bot accounts'
          }
          icon={Users}
          color="text-brand-600"
          bg="bg-brand-50"
          onClick={() => { setStatusFilter('ALL'); setOffset(0); }}
          active={statusFilter === 'ALL'}
        />
        <SummaryCard
          title="Active Accounts"
          value={stats.active || 0}
          subtext="Good standing & verified"
          icon={UserCheck}
          color="text-emerald-600"
          bg="bg-emerald-50"
          onClick={() => { setStatusFilter('ACTIVE'); setOffset(0); }}
          active={statusFilter === 'ACTIVE'}
        />
        <SummaryCard
          title="Suspended / Blocked"
          value={(stats.suspended || 0) + (stats.blocked || 0)}
          subtext={`${stats.suspended || 0} suspended • ${stats.blocked || 0} blocked`}
          icon={Ban}
          color="text-rose-600"
          bg="bg-rose-50"
          badgeText={(stats.suspended || 0) + (stats.blocked || 0) > 0 ? 'Restricted' : undefined}
          onClick={() => { setStatusFilter('SUSPENDED'); setOffset(0); }}
          active={statusFilter === 'SUSPENDED' || statusFilter === 'BLOCKED'}
        />
        <SummaryCard
          title="Available Balances"
          value={`৳${(stats.total_available_bdt || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`}
          subtext="Total user liquid balance volume"
          icon={Wallet}
          color="text-indigo-600"
          bg="bg-indigo-50"
        />
      </div>

      <Card>
        {/* Filters and Search */}
        <div className="p-4 border-b border-slate-100 flex flex-col gap-3">
          <div className="flex flex-col sm:flex-row gap-3 items-center justify-between">
            <div className="flex gap-1 bg-slate-100 p-1 rounded-lg w-full sm:w-auto">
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

            <form onSubmit={handleSearchSubmit} className="w-full sm:w-80 flex gap-2 relative">
              <div className="relative flex-1">
                <Input
                  icon={Search}
                  placeholder="Search by ID or username..."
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

          {/* Active Filter Chips */}
          <ActiveFilterBar
            filters={[
              statusFilter !== 'ALL' && {
                label: 'Status',
                value: STATUS_TABS.find((t) => t.key === statusFilter)?.label || statusFilter,
                onClear: () => { setStatusFilter('ALL'); setOffset(0); },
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
              setSearchInput('');
              setSearchTerm('');
              setOffset(0);
            }}
          />
        </div>

        {/* Users Table */}
        {loading ? (
          <div className="py-16 flex justify-center">
            <LoadingSpinner size="lg" text="Loading users from database..." />
          </div>
        ) : (!Array.isArray(users) || users.length === 0) ? (
          <EmptyState
            title="No users found"
            description={searchTerm ? `No users matched "${searchTerm}".` : 'No users in this standing.'}
            actionLabel="Reset Search"
            onAction={() => {
              setStatusFilter('ALL');
              setSearchInput('');
              setSearchTerm('');
              setSortBy('balance_minor');
              setSortDir('desc');
              setOffset(0);
            }}
          />
        ) : (
          <>
            <Table>
              <TableHead>
                <tr>
                  <TableCell isHeader>
                    <button
                      type="button"
                      onClick={() => handleSort('user_id')}
                      className="flex items-center gap-1 font-semibold hover:text-slate-900 transition-colors"
                    >
                      Telegram ID
                      {renderSortIcon('user_id')}
                    </button>
                  </TableCell>
                  <TableCell isHeader>Name / Handle</TableCell>
                  <TableCell isHeader>
                    <button
                      type="button"
                      onClick={() => handleSort('balance_minor')}
                      className="flex items-center gap-1 font-semibold hover:text-slate-900 transition-colors"
                    >
                      Available Balance
                      {renderSortIcon('balance_minor')}
                    </button>
                  </TableCell>
                  <TableCell isHeader>
                    <button
                      type="button"
                      onClick={() => handleSort('status')}
                      className="flex items-center gap-1 font-semibold hover:text-slate-900 transition-colors"
                    >
                      Status
                      {renderSortIcon('status')}
                    </button>
                  </TableCell>
                  <TableCell isHeader>
                    <button
                      type="button"
                      onClick={() => handleSort('created_at')}
                      className="flex items-center gap-1 font-semibold hover:text-slate-900 transition-colors"
                    >
                      Joined
                      {renderSortIcon('created_at')}
                    </button>
                  </TableCell>
                  <TableCell isHeader className="text-right">Actions</TableCell>
                </tr>
              </TableHead>
              <TableBody>
                {users.map((u, idx) => {
                  const rawUid = u.telegram_id ?? u.uid ?? u.user_id ?? u.id ?? (u.username ? `@${String(u.username).replace(/^@/, '')}` : null);
                  const cleanedUid = typeof rawUid === 'string' && rawUid.startsWith('user_')
                    ? rawUid.slice(5)
                    : rawUid;
                  const resolvedUserId = (cleanedUid !== null && cleanedUid !== undefined && String(cleanedUid).trim() !== '' && String(cleanedUid).trim().toUpperCase() !== 'N/A')
                    ? cleanedUid
                    : (u.username ? `@${String(u.username).replace(/^@/, '')}` : null);
                  const rawJoinedDate = u.created_at || u.joined_at || u.registered_at || u.updated_at || u.last_active;
                  const formattedJoinedDate = rawJoinedDate
                    ? String(rawJoinedDate).split('T')[0].split(' ')[0]
                    : 'N/A';
                  const availBdt = typeof u.available_bdt === 'number'
                    ? u.available_bdt
                    : (typeof u.balance_minor === 'number' ? u.balance_minor / 100 : 0);
                  const pendBdt = typeof u.reserved_bdt === 'number'
                    ? u.reserved_bdt
                    : (typeof u.pending_minor === 'number' ? u.pending_minor / 100 : 0);
                  return (
                    <TableRow
                      key={resolvedUserId || `user-${idx}`}
                      className="hover:bg-slate-50/70 cursor-pointer"
                      onClick={() => resolvedUserId && handleOpenUser(resolvedUserId)}
                    >
                      <TableCell className="font-mono text-xs text-slate-600 font-semibold">
                        {resolvedUserId || 'N/A'}
                      </TableCell>
                      <TableCell>
                        <div className="font-medium text-slate-900 leading-tight">
                          {u.display_name || (u.first_name || u.last_name ? `${u.first_name || ''} ${u.last_name || ''}`.trim() : null) || (u.username ? `@${String(u.username).replace(/^@/, '')}` : null) || `User ${resolvedUserId}`}
                        </div>
                        <div className="text-xs text-slate-400 mt-0.5">
                          {u.username ? `@${String(u.username).replace(/^@/, '')}` : 'No username'}
                        </div>
                      </TableCell>
                      <TableCell className="font-bold text-slate-900">
                        ৳{availBdt.toFixed(2)} BDT
                      </TableCell>
                      <TableCell>{getStatusBadge(u.account_status || u.status || 'ACTIVE')}</TableCell>
                      <TableCell className="text-xs text-slate-400">
                        {formattedJoinedDate}
                      </TableCell>
                      <TableCell className="text-right">
                        <Button
                          size="sm"
                          variant="ghost"
                          className="text-brand-600 hover:text-brand-700 hover:bg-brand-50 font-semibold"
                          onClick={(e) => {
                            e.stopPropagation();
                            if (resolvedUserId) handleOpenUser(resolvedUserId);
                          }}
                        >
                          Inspect Profile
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
                <span className="font-semibold text-slate-800">{total}</span> users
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

      {/* User Inspection Drawer (Phase 3, Milestone 3.3) */}
      <UserInspectionDrawer
        isOpen={isDrawerOpen}
        onClose={handleCloseDrawer}
        userId={selectedUserId}
        onUserUpdated={fetchUsers}
      />
    </div>
  );
}
export default UsersPage;

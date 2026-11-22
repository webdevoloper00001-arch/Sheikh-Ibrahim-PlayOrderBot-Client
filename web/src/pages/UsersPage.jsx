import React, { useState, useEffect, useCallback } from 'react';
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
  Users,
} from 'lucide-react';
import { Card } from '../components/common/Card';
import { Table, TableHead, TableBody, TableRow, TableCell } from '../components/common/Table';
import { Badge } from '../components/common/Badge';
import { Input } from '../components/common/Input';
import { Button } from '../components/common/Button';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { EmptyState } from '../components/common/EmptyState';
import { AlertBanner } from '../components/common/AlertBanner';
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
  const [sortBy, setSortBy] = useState('created_at');
  const [sortDir, setSortDir] = useState('desc');

  const [users, setUsers] = useState([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const limit = 20;

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [actionSuccess, setActionSuccess] = useState(null);

  // User Inspection Drawer State (Phase 3, Milestone 3.3)
  const [selectedUserId, setSelectedUserId] = useState(null);
  const [isDrawerOpen, setIsDrawerOpen] = useState(false);

  const fetchUsers = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await usersApi.list({
        status: statusFilter,
        search: searchTerm,
        sort_by: sortBy,
        sort_dir: sortDir,
        limit,
        offset,
      });

      if (res.ok) {
        setUsers(Array.isArray(res.users) ? res.users : []);
        setTotal(typeof res.total === 'number' ? res.total : 0);
      } else {
        setError(res.message || 'Failed to retrieve users.');
      }
    } catch (err) {
      setError(err?.message || 'Error querying users from database.');
    } finally {
      setLoading(false);
    }
  }, [statusFilter, searchTerm, sortBy, sortDir, offset]);

  useEffect(() => {
    fetchUsers();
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
      setSortDir('desc');
    }
    setOffset(0);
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

      <Card>
        {/* Filters and Search */}
        <div className="p-4 border-b border-slate-100 flex flex-col sm:flex-row gap-3 items-center justify-between">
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

          <form onSubmit={handleSearchSubmit} className="w-full sm:w-72 flex gap-2">
            <Input
              icon={Search}
              placeholder="Search by ID or username..."
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
            />
            <Button size="sm" type="submit" variant="primary">
              Filter
            </Button>
          </form>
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
              setSortBy('created_at');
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
                      <ArrowUpDown className={`w-3 h-3 ${sortBy === 'user_id' ? 'text-brand-600 font-bold' : 'text-slate-400'}`} />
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
                      <ArrowUpDown className={`w-3 h-3 ${sortBy === 'balance_minor' ? 'text-brand-600 font-bold' : 'text-slate-400'}`} />
                    </button>
                  </TableCell>
                  <TableCell isHeader>Pending Balance</TableCell>
                  <TableCell isHeader>
                    <button
                      type="button"
                      onClick={() => handleSort('status')}
                      className="flex items-center gap-1 font-semibold hover:text-slate-900 transition-colors"
                    >
                      Status
                      <ArrowUpDown className={`w-3 h-3 ${sortBy === 'status' ? 'text-brand-600 font-bold' : 'text-slate-400'}`} />
                    </button>
                  </TableCell>
                  <TableCell isHeader>
                    <button
                      type="button"
                      onClick={() => handleSort('created_at')}
                      className="flex items-center gap-1 font-semibold hover:text-slate-900 transition-colors"
                    >
                      Joined
                      <ArrowUpDown className={`w-3 h-3 ${sortBy === 'created_at' ? 'text-brand-600 font-bold' : 'text-slate-400'}`} />
                    </button>
                  </TableCell>
                  <TableCell isHeader className="text-right">Actions</TableCell>
                </tr>
              </TableHead>
              <TableBody>
                {users.map((u, idx) => {
                  const resolvedUserId = u.user_id ?? u.telegram_id ?? u.id;
                  const availBdt = typeof u.available_bdt === 'number' ? u.available_bdt : (u.balance_minor > 1000 && u.balance_minor % 100 === 0 ? u.balance_minor / 100 : (u.balance_minor || 0));
                  const pendBdt = typeof u.reserved_bdt === 'number' ? u.reserved_bdt : (u.pending_minor > 1000 && u.pending_minor % 100 === 0 ? u.pending_minor / 100 : (u.pending_minor || 0));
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
                        <div className="font-medium text-slate-900">
                          {u.first_name || 'Anonymous User'} {u.last_name || ''}
                        </div>
                        <div className="text-xs text-slate-400">
                          {u.username ? `@${u.username}` : 'No username'}
                        </div>
                      </TableCell>
                      <TableCell className="font-bold text-slate-900">
                        ৳{availBdt.toLocaleString()} BDT
                      </TableCell>
                      <TableCell className="text-xs text-slate-500">
                        {pendBdt > 0 ? `৳${pendBdt.toLocaleString()} BDT` : '৳0 BDT'}
                      </TableCell>
                      <TableCell>{getStatusBadge(u.account_status || u.status || 'ACTIVE')}</TableCell>
                      <TableCell className="text-xs text-slate-400">
                        {u.created_at ? u.created_at.split('T')[0] : 'N/A'}
                      </TableCell>
                      <TableCell className="text-right">
                        <Button
                          size="sm"
                          variant="ghost"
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

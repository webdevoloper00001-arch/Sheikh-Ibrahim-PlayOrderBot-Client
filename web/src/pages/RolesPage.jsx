import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  ShieldCheck,
  UserPlus,
  Key,
  RefreshCw,
  Edit2,
  Trash2,
  Power,
  ShieldAlert,
  User,
  AlertTriangle,
  Lock,
} from 'lucide-react';
import { Card, CardHeader, CardBody } from '../components/common/Card';
import { Table, TableHead, TableBody, TableRow, TableCell } from '../components/common/Table';
import { Badge } from '../components/common/Badge';
import { Button } from '../components/common/Button';
import { Input } from '../components/common/Input';
import { Modal } from '../components/common/Modal';
import { AlertBanner } from '../components/common/AlertBanner';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { rolesApi } from '../api/roles';
import { getCachedUser } from '../api/client';

export function RolesPage() {
  const [admins, setAdmins] = useState([]);
  const [rolesList, setRolesList] = useState([]);
  const [currentAdminId, setCurrentAdminId] = useState(null);
  const [canEdit, setCanEdit] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);

  // Add / Edit Modal states
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [editingAdmin, setEditingAdmin] = useState(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [modalError, setModalError] = useState(null);

  // Form fields
  const [formData, setFormData] = useState({
    telegram_id: '',
    name: '',
    role: 'support_agent',
    status: 'active',
    reason: '',
  });

  // Delete modal state
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [deleteReason, setDeleteReason] = useState('');
  const [isDeleting, setIsDeleting] = useState(false);

  // Current user cache
  const cachedUser = useMemo(() => getCachedUser(), []);

  const fetchAdminsAndRoles = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const [adminsRes, rolesRes] = await Promise.all([
        rolesApi.listAdmins(),
        rolesApi.getRoles(),
      ]);

      if (adminsRes && adminsRes.admins) {
        setAdmins(adminsRes.admins);
        setCanEdit(Boolean(adminsRes.can_edit));
        setCurrentAdminId(adminsRes.current_admin_id);
      } else {
        setAdmins([]);
      }

      if (rolesRes && rolesRes.roles) {
        setRolesList(rolesRes.roles);
      }
    } catch (err) {
      console.error('Failed to load admin roles data:', err);
      setError(err.message || 'Failed to load administrator accounts.');
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchAdminsAndRoles();
    if (cachedUser && cachedUser.role === 'super_admin') {
      setCanEdit(true);
    }
  }, [fetchAdminsAndRoles, cachedUser]);

  const activeSuperAdminCount = useMemo(() => {
    return admins.filter((a) => a.role === 'super_admin' && a.status === 'active').length;
  }, [admins]);

  const openAddModal = () => {
    setEditingAdmin(null);
    setFormData({
      telegram_id: '',
      name: '',
      role: 'support_agent',
      status: 'active',
      reason: '',
    });
    setModalError(null);
    setIsModalOpen(true);
  };

  const openEditModal = (admin) => {
    setEditingAdmin(admin);
    setFormData({
      telegram_id: admin.telegram_id,
      name: admin.name || '',
      role: admin.role || 'support_agent',
      status: admin.status || 'active',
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
      if (editingAdmin) {
        await rolesApi.updateAdmin(editingAdmin.telegram_id, {
          name: formData.name.trim(),
          role: formData.role,
          status: formData.status,
          reason: formData.reason.trim() || 'Updated admin role via Admin Panel',
        });
        setSuccessMsg(`Administrator account ${editingAdmin.telegram_id} updated.`);
      } else {
        const tid = parseInt(formData.telegram_id, 10);
        if (!tid || tid <= 0) throw new Error('Valid positive Telegram User ID required.');

        await rolesApi.createAdmin({
          telegram_id: tid,
          name: formData.name.trim(),
          role: formData.role,
          reason: formData.reason.trim() || 'Created admin account via Admin Panel',
        });
        setSuccessMsg(`Administrator account ${tid} successfully registered.`);
      }

      setIsModalOpen(false);
      await fetchAdminsAndRoles();
    } catch (err) {
      setModalError(err.message || 'Operation failed.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleDelete = async () => {
    if (!deleteTarget) return;
    setIsDeleting(true);
    try {
      await rolesApi.deleteAdmin(deleteTarget.telegram_id, deleteReason || 'Removed via Admin Panel');
      setSuccessMsg(`Administrator account ${deleteTarget.telegram_id} removed.`);
      setDeleteTarget(null);
      setDeleteReason('');
      await fetchAdminsAndRoles();
    } catch (err) {
      setError(err.message || 'Failed to remove admin account.');
    } finally {
      setIsDeleting(false);
    }
  };

  const getRoleBadgeVariant = (role) => {
    const r = String(role || '').toLowerCase();
    if (r === 'super_admin') return 'primary';
    if (r === 'support_agent') return 'warning';
    if (r === 'auditor') return 'neutral';
    return 'neutral';
  };

  const getRoleDisplayName = (role) => {
    const found = rolesList.find((r) => r.id === role);
    if (found) return found.name;
    if (role === 'super_admin') return 'Super Admin';
    if (role === 'support_agent') return 'Support Agent';
    if (role === 'auditor') return 'Auditor / Compliance';
    return role;
  };

  const getRoleScope = (role) => {
    const found = rolesList.find((r) => r.id === role);
    if (found) return found.scope;
    if (role === 'super_admin') return 'Full System Access';
    if (role === 'support_agent') return 'Orders, Disputes & Notes';
    if (role === 'auditor') return 'Read-Only Audit & Ledger';
    return 'Standard Privileges';
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            <ShieldCheck className="w-5 h-5 text-indigo-600" />
            Admin Roles & Permissions (RBAC)
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            Manage privileged administrator accounts, granular role scopes, and institutional access control.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="ghost"
            icon={RefreshCw}
            onClick={fetchAdminsAndRoles}
            disabled={isLoading}
          >
            Refresh
          </Button>
          {canEdit && (
            <Button size="sm" icon={UserPlus} onClick={openAddModal}>
              Add Admin
            </Button>
          )}
        </div>
      </div>

      {/* Notifications */}
      {error && (
        <AlertBanner
          variant="error"
          title="RBAC Error"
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

      {/* View-Only Banner */}
      {!canEdit && !isLoading && (
        <div className="bg-amber-50 border border-amber-200 rounded-lg p-3.5 flex items-start gap-3">
          <ShieldAlert className="w-4 h-4 text-amber-600 mt-0.5 flex-shrink-0" />
          <div className="text-xs text-amber-800">
            <span className="font-semibold">View-Only Access: </span>
            You have read-only access to admin accounts. Only Super Administrators can add, edit, or remove privileged roles.
          </div>
        </div>
      )}

      {/* Defined Roles Grid */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        {rolesList.map((r) => (
          <Card key={r.id} className="bg-slate-50/50">
            <CardBody className="p-4">
              <div className="flex items-center justify-between mb-1.5">
                <span className="font-semibold text-xs text-slate-900">{r.name}</span>
                <Badge variant={getRoleBadgeVariant(r.id)}>{r.id}</Badge>
              </div>
              <p className="text-[11px] text-slate-500 leading-relaxed">{r.scope}</p>
            </CardBody>
          </Card>
        ))}
      </div>

      {/* Admins Table */}
      <Card>
        <CardHeader
          title="Privileged Administrator Accounts"
          subtitle={`${admins.length} total administrative accounts registered`}
        />
        {isLoading ? (
          <div className="flex items-center justify-center p-12">
            <LoadingSpinner size="lg" />
          </div>
        ) : admins.length === 0 ? (
          <div className="p-12 text-center text-slate-500">
            <ShieldCheck className="w-10 h-10 text-slate-300 mx-auto mb-3" />
            <p className="text-sm font-medium text-slate-700">No Admin Accounts</p>
            <p className="text-xs text-slate-500 mt-1">Zero administrator accounts found.</p>
          </div>
        ) : (
          <Table>
            <TableHead>
              <tr>
                <TableCell isHeader>Telegram User ID</TableCell>
                <TableCell isHeader>Admin Name</TableCell>
                <TableCell isHeader>Assigned Role</TableCell>
                <TableCell isHeader>Scope</TableCell>
                <TableCell isHeader>Status</TableCell>
                <TableCell isHeader className="text-right">Actions</TableCell>
              </tr>
            </TableHead>
            <TableBody>
              {admins.map((a) => {
                const isSelf = currentAdminId && a.telegram_id === currentAdminId;
                const isLastSuper = a.role === 'super_admin' && activeSuperAdminCount <= 1 && a.status === 'active';

                return (
                  <TableRow key={a.telegram_id} className="hover:bg-slate-50/50">
                    <TableCell className="font-mono text-xs text-slate-900 font-semibold">
                      <div className="flex items-center gap-1.5">
                        <span>{a.telegram_id}</span>
                        {isSelf && (
                          <span className="bg-indigo-100 text-indigo-700 text-[10px] px-1.5 py-0.5 rounded font-sans font-bold">
                            YOU
                          </span>
                        )}
                        {isLastSuper && (
                          <span className="bg-amber-100 text-amber-800 text-[10px] px-1.5 py-0.5 rounded font-sans font-medium flex items-center gap-0.5" title="Cannot be demoted or removed">
                            <Lock className="w-2.5 h-2.5" />
                            PRIMARY
                          </span>
                        )}
                      </div>
                    </TableCell>
                    <TableCell className="font-medium text-slate-900 text-xs">
                      {a.name || 'Unnamed Admin'}
                    </TableCell>
                    <TableCell>
                      <Badge variant={getRoleBadgeVariant(a.role)}>
                        {getRoleDisplayName(a.role)}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-xs text-slate-500 max-w-xs truncate">
                      {getRoleScope(a.role)}
                    </TableCell>
                    <TableCell>
                      <Badge variant={a.status === 'active' ? 'success' : 'neutral'} dot>
                        {a.status || 'active'}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-right">
                      {canEdit ? (
                        <div className="flex items-center justify-end gap-1">
                          <Button
                            size="xs"
                            variant="ghost"
                            icon={Edit2}
                            onClick={() => openEditModal(a)}
                          >
                            Edit
                          </Button>
                          <Button
                            size="xs"
                            variant="ghost"
                            icon={Trash2}
                            onClick={() => setDeleteTarget(a)}
                            disabled={isSelf || isLastSuper}
                            title={isSelf ? 'Cannot delete your own account' : isLastSuper ? 'Cannot delete last Super Admin' : 'Remove Admin'}
                            className="text-rose-600 hover:text-rose-700 hover:bg-rose-50 disabled:opacity-40"
                          >
                            Remove
                          </Button>
                        </div>
                      ) : (
                        <Button size="xs" variant="ghost" onClick={() => openEditModal(a)}>
                          View
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </Card>

      {/* Add / Edit Admin Modal */}
      <Modal
        isOpen={isModalOpen}
        onClose={() => setIsModalOpen(false)}
        title={editingAdmin ? (canEdit ? `Edit Admin: ${editingAdmin.name}` : `View Admin: ${editingAdmin.name}`) : 'Add Administrator'}
        maxWidth="max-w-md"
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

          {!editingAdmin ? (
            <Input
              label="Telegram User ID (Numeric)"
              id="admin-telegram-id"
              type="number"
              value={formData.telegram_id}
              onChange={(e) => setFormData({ ...formData, telegram_id: e.target.value })}
              placeholder="e.g. 1815918735"
              helperText="The user's unique numeric Telegram ID."
              required
              disabled={!canEdit || isSubmitting}
            />
          ) : (
            <div className="bg-slate-50 p-2.5 rounded border border-slate-200 text-xs text-slate-700">
              <span className="text-slate-400 block text-[10px] uppercase font-semibold">Telegram ID</span>
              <span className="font-mono font-bold text-slate-900">{editingAdmin.telegram_id}</span>
            </div>
          )}

          <Input
            label="Admin Full Name / Identifier"
            id="admin-name"
            value={formData.name}
            onChange={(e) => setFormData({ ...formData, name: e.target.value })}
            placeholder="e.g. Zubair, Support Agent 1"
            required
            disabled={!canEdit || isSubmitting}
          />

          <div>
            <label htmlFor="admin-role" className="block text-xs font-medium text-slate-700 mb-1">
              Assigned Role
            </label>
            <select
              id="admin-role"
              value={formData.role}
              onChange={(e) => setFormData({ ...formData, role: e.target.value })}
              className="block w-full rounded-lg border border-slate-300 text-xs py-2 px-3 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500 disabled:bg-slate-50"
              disabled={!canEdit || isSubmitting || (editingAdmin && editingAdmin.role === 'super_admin' && activeSuperAdminCount <= 1)}
            >
              <option value="super_admin">Super Admin (Full Access)</option>
              <option value="support_agent">Support Agent (Orders, Disputes, Notes)</option>
              <option value="auditor">Auditor (Read-Only Compliance)</option>
            </select>
            {editingAdmin && editingAdmin.role === 'super_admin' && activeSuperAdminCount <= 1 && (
              <p className="text-[11px] text-amber-600 mt-1">
                Role locked: This is the only active Super Admin account.
              </p>
            )}
          </div>

          {editingAdmin && (
            <div>
              <label htmlFor="admin-status" className="block text-xs font-medium text-slate-700 mb-1">
                Account Status
              </label>
              <select
                id="admin-status"
                value={formData.status}
                onChange={(e) => setFormData({ ...formData, status: e.target.value })}
                className="block w-full rounded-lg border border-slate-300 text-xs py-2 px-3 focus:outline-none focus:border-brand-500 focus:ring-1 focus:ring-brand-500 disabled:bg-slate-50"
                disabled={!canEdit || isSubmitting || (editingAdmin.role === 'super_admin' && activeSuperAdminCount <= 1)}
              >
                <option value="active">Active</option>
                <option value="inactive">Inactive</option>
              </select>
            </div>
          )}

          {canEdit && (
            <Input
              label="Audit Reason"
              id="admin-reason"
              value={formData.reason}
              onChange={(e) => setFormData({ ...formData, reason: e.target.value })}
              placeholder="Justification for role creation / update (Audit Trail)"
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
                {isSubmitting ? 'Saving...' : editingAdmin ? 'Update Account' : 'Register Admin'}
              </Button>
            )}
          </div>
        </form>
      </Modal>

      {/* Delete Admin Confirmation Modal */}
      <Modal
        isOpen={Boolean(deleteTarget)}
        onClose={() => setDeleteTarget(null)}
        title="Remove Administrator Account"
        maxWidth="max-w-md"
      >
        <div className="space-y-4">
          <p className="text-sm text-slate-600">
            Are you sure you want to remove administrator{' '}
            <strong className="text-slate-900">{deleteTarget?.name}</strong> ({deleteTarget?.telegram_id})?
            This administrator will lose all operational permissions immediately.
          </p>

          <Input
            label="Reason for Removal"
            id="admin-delete-reason"
            value={deleteReason}
            onChange={(e) => setDeleteReason(e.target.value)}
            placeholder="e.g. Employee offboarding / role revocation"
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
              {isDeleting ? 'Removing...' : 'Remove Admin'}
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}

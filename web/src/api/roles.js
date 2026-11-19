/**
 * PlayOrderBot — Admin Roles & RBAC Management API (Phase 4, Milestone 4.6)
 *
 * Encapsulates listing system roles, managing privileged admin accounts,
 * role transitions, and account status updates.
 */

import { apiClient } from './client';

export const rolesApi = {
  async getRoles() {
    return apiClient('/api/admin/roles');
  },

  async listAdmins() {
    return apiClient('/api/admin/roles/admins');
  },

  async createAdmin(payload) {
    return apiClient('/api/admin/roles/admins', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async updateAdmin(telegramId, payload) {
    return apiClient(`/api/admin/roles/admins/${encodeURIComponent(telegramId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },

  async deleteAdmin(telegramId, reason = '') {
    return apiClient(`/api/admin/roles/admins/${encodeURIComponent(telegramId)}`, {
      method: 'DELETE',
      body: JSON.stringify({ reason }),
    });
  },
};

/**
 * PlayOrderBot — Payment Methods API (Phase 4, Milestone 4.2)
 *
 * Encapsulates global system payment methods management:
 * listing, creating, updating, and deleting payment methods.
 */

import { apiClient } from './client';

function buildQuery(params = {}) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') {
      q.append(k, String(v));
    }
  }
  const s = q.toString();
  return s ? `?${s}` : '';
}

export const paymentMethodsApi = {
  async list(params = {}) {
    return apiClient(`/api/admin/payment-methods${buildQuery(params)}`);
  },

  async get(id) {
    return apiClient(`/api/admin/payment-methods/${encodeURIComponent(id)}`);
  },

  async create(payload) {
    return apiClient('/api/admin/payment-methods', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async update(id, payload) {
    return apiClient(`/api/admin/payment-methods/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },

  async delete(id, reason = '') {
    return apiClient(`/api/admin/payment-methods/${encodeURIComponent(id)}`, {
      method: 'DELETE',
      body: JSON.stringify({ reason }),
    });
  },

  async initializeDefaults(reason = '') {
    return apiClient('/api/admin/payment-methods/initialize', {
      method: 'POST',
      body: JSON.stringify({ reason }),
    });
  },
};

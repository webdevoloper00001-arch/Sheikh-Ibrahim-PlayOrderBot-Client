/**
 * PlayOrderBot — Live Bot Settings API (Phase 4, Milestone 4.1)
 *
 * Encapsulates live settings queries, single/batch mutations,
 * and institutional change audit history queries.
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

export const settingsApi = {
  async get() {
    return apiClient('/api/admin/settings');
  },

  async getSetting(key) {
    return apiClient(`/api/admin/settings/${encodeURIComponent(key)}`);
  },

  async update(keyOrSettings, value = undefined, reason = '') {
    let payload;
    if (typeof keyOrSettings === 'string') {
      payload = { key: keyOrSettings, value, reason };
    } else {
      payload = { settings: keyOrSettings, reason };
    }
    return apiClient('/api/admin/settings', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async updateSingle(key, value, reason = '') {
    return apiClient(`/api/admin/settings/${encodeURIComponent(key)}`, {
      method: 'PATCH',
      body: JSON.stringify({ value, reason }),
    });
  },

  async getHistory(params = {}) {
    return apiClient(`/api/admin/settings/history${buildQuery(params)}`);
  },
};

/**
 * PlayOrderBot — Telegram Broadcast API (Phase 4, Milestone 4.5 & Module 08)
 *
 * Encapsulates audience calculations, preview rendering, test message dispatch,
 * campaign creation, queue inspection, draft updates, scheduling, and live rate-limited dispatch.
 */

import { apiClient } from './client';

export const broadcastApi = {
  async getStats() {
    return apiClient('/api/admin/broadcast/stats');
  },

  async getAudience(target = 'all') {
    return apiClient(`/api/admin/broadcast/audience?target=${encodeURIComponent(target)}`);
  },

  async sendTest(payload) {
    return apiClient('/api/admin/broadcast/send-test', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async listCampaigns(params = {}) {
    const q = new URLSearchParams();
    if (params.status && params.status !== 'ALL') q.set('status', params.status);
    if (params.search) q.set('search', params.search);
    if (params.limit) q.set('limit', String(params.limit));
    if (params.offset) q.set('offset', String(params.offset));
    const qs = q.toString();
    return apiClient(`/api/admin/broadcast/campaigns${qs ? `?${qs}` : ''}`);
  },

  async getCampaign(campaignId) {
    return apiClient(`/api/admin/broadcast/campaigns/${encodeURIComponent(campaignId)}`);
  },

  async createCampaign(payload) {
    return apiClient('/api/admin/broadcast/campaigns', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async updateCampaign(campaignId, payload) {
    return apiClient(`/api/admin/broadcast/campaigns/${encodeURIComponent(campaignId)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
  },

  async dispatchCampaign(campaignId) {
    return apiClient(`/api/admin/broadcast/campaigns/${encodeURIComponent(campaignId)}/dispatch`, {
      method: 'POST',
    });
  },

  async cancelCampaign(campaignId) {
    return apiClient(`/api/admin/broadcast/campaigns/${encodeURIComponent(campaignId)}/cancel`, {
      method: 'POST',
    });
  },
};

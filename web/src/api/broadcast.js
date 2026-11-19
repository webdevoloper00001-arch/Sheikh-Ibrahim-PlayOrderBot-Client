/**
 * PlayOrderBot — Telegram Broadcast API (Phase 4, Milestone 4.5)
 *
 * Encapsulates audience calculations, preview rendering, test message dispatch,
 * campaign creation, queue inspection, and live rate-limited dispatch.
 */

import { apiClient } from './client';

export const broadcastApi = {
  async getAudience(target = 'all') {
    return apiClient(`/api/admin/broadcast/audience?target=${encodeURIComponent(target)}`);
  },

  async sendTest(payload) {
    return apiClient('/api/admin/broadcast/send-test', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async listCampaigns() {
    return apiClient('/api/admin/broadcast/campaigns');
  },

  async createCampaign(payload) {
    return apiClient('/api/admin/broadcast/campaigns', {
      method: 'POST',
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

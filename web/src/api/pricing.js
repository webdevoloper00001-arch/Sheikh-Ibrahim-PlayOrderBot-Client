/**
 * PlayOrderBot Admin Control Center — Currency & Pricing Management API Client
 *
 * Encapsulates backend calls for:
 * 1. Currencies & Conversion Ratios CRUD
 * 2. Reward Rates & Impact Preview
 * 3. Pricing Rules & Simulation
 * 4. Configuration Change Audit Trail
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

export const pricingApi = {
  // --- Overview ---
  async getOverview() {
    return apiClient('/api/admin/pricing/overview');
  },

  // --- Currencies ---
  async listCurrencies(params = {}) {
    return apiClient(`/api/admin/pricing/currencies${buildQuery(params)}`);
  },

  async getCurrency(code) {
    return apiClient(`/api/admin/pricing/currencies/${encodeURIComponent(code)}`);
  },

  async addCurrency(data) {
    return apiClient('/api/admin/pricing/currencies', {
      method: 'POST',
      body: JSON.stringify(data),
    });
  },

  async updateCurrency(code, data) {
    return apiClient(`/api/admin/pricing/currencies/${encodeURIComponent(code)}`, {
      method: 'PUT',
      body: JSON.stringify(data),
    });
  },

  async toggleCurrency(code, status, reason = '') {
    return apiClient(`/api/admin/pricing/currencies/${encodeURIComponent(code)}/toggle`, {
      method: 'PATCH',
      body: JSON.stringify({ status, reason }),
    });
  },

  async deleteCurrency(code, reason = '') {
    return apiClient(`/api/admin/pricing/currencies/${encodeURIComponent(code)}`, {
      method: 'DELETE',
      body: JSON.stringify({ reason }),
    });
  },

  // --- Reward Rates ---
  async getRates() {
    return apiClient('/api/admin/pricing/rates');
  },

  async updateRate(rewardType, rateBdt, reason = '') {
    return apiClient('/api/admin/pricing/rates', {
      method: 'POST',
      body: JSON.stringify({ reward_type: rewardType, rate_bdt: rateBdt, reason }),
    });
  },

  async updateRates(ratesMap, reason = '') {
    return apiClient('/api/admin/pricing/rates', {
      method: 'POST',
      body: JSON.stringify({ rates: ratesMap, reason }),
    });
  },

  async toggleRewardType(rewardType, status, reason = '') {
    return apiClient(`/api/admin/pricing/rates/${encodeURIComponent(rewardType)}/toggle`, {
      method: 'PATCH',
      body: JSON.stringify({ status, reason }),
    });
  },

  async previewRateImpact(rewardType, newRate, sampleAmounts = [1, 5, 10, 50, 100]) {
    return apiClient('/api/admin/pricing/rates/preview', {
      method: 'POST',
      body: JSON.stringify({ reward_type: rewardType, new_rate: newRate, sample_amounts: sampleAmounts }),
    });
  },

  // --- Pricing Rules ---
  async listRules(params = {}) {
    return apiClient(`/api/admin/pricing/rules${buildQuery(params)}`);
  },

  async getRule(id) {
    return apiClient(`/api/admin/pricing/rules/${encodeURIComponent(id)}`);
  },

  async addRule(data) {
    return apiClient('/api/admin/pricing/rules', {
      method: 'POST',
      body: JSON.stringify(data),
    });
  },

  async updateRule(id, data) {
    return apiClient(`/api/admin/pricing/rules/${encodeURIComponent(id)}`, {
      method: 'PUT',
      body: JSON.stringify(data),
    });
  },

  async toggleRule(id, status, reason = '') {
    return apiClient(`/api/admin/pricing/rules/${encodeURIComponent(id)}/toggle`, {
      method: 'PATCH',
      body: JSON.stringify({ status, reason }),
    });
  },

  async deleteRule(id, reason = '') {
    return apiClient(`/api/admin/pricing/rules/${encodeURIComponent(id)}`, {
      method: 'DELETE',
      body: JSON.stringify({ reason }),
    });
  },

  async previewRule(ruleData, samplePrices = [1.0, 5.0, 10.0, 20.0, 50.0]) {
    return apiClient('/api/admin/pricing/rules/preview', {
      method: 'POST',
      body: JSON.stringify({ ...ruleData, sample_prices: samplePrices }),
    });
  },

  // --- Configuration History ---
  async getHistory(params = {}) {
    return apiClient(`/api/admin/pricing/history${buildQuery(params)}`);
  },
};

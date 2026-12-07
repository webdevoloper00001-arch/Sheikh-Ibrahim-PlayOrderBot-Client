/**
 * PlayOrderBot — Financial Reports & Analytics API (Phase 4, Milestone 4.4)
 *
 * Encapsulates report generation, live metric queries, and CSV/PDF export downloads.
 */

import { apiClient, getSessionToken, getCsrfToken, resolveApiUrl } from './client';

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

export const reportsApi = {
  async getReport(params = {}) {
    return apiClient(`/api/admin/reports${buildQuery(params)}`);
  },

  async downloadExport(params = {}) {
    const query = buildQuery(params);
    const token = getSessionToken();
    const csrf = getCsrfToken();
    const headers = {};
    if (token) headers['Authorization'] = `Bearer ${token}`;
    if (csrf) headers['X-CSRF-Token'] = csrf;

    const res = await fetch(resolveApiUrl(`/api/admin/reports/export${query}`), {
      method: 'GET',
      headers,
    });

    if (!res.ok) {
      let errMsg = `Export download failed (HTTP ${res.status})`;
      try {
        const errJson = await res.json();
        errMsg = errJson.message || errMsg;
      } catch {
        // Not JSON
      }
      throw new Error(errMsg);
    }

    const blob = await res.blob();
    const disposition = res.headers.get('content-disposition') || '';
    let filename = `report_${params.type || 'statement'}_${Date.now()}.${params.format === 'pdf' ? 'pdf' : 'csv'}`;
    const filenameMatch = disposition.match(/filename="?([^";]+)"?/i);
    if (filenameMatch && filenameMatch[1]) {
      filename = filenameMatch[1];
    }

    // Trigger download
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    window.URL.revokeObjectURL(url);
    return true;
  },
};

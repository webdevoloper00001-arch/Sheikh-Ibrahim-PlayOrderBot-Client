/**
 * PlayOrderBot Admin Control Center — Modular API Client
 *
 * Implements persistent unified admin session management using localStorage
 * with sessionStorage fallback and HttpOnly session cookies.
 * Strictly adheres to single-Render backend endpoints under /api/admin/*.
 */

const SESSION_TOKEN_KEY = 'admin_session_token';
const CSRF_TOKEN_KEY = 'admin_csrf_token';
const USER_DATA_KEY = 'admin_user_data';

export const getSessionToken = () => {
  try {
    return localStorage.getItem(SESSION_TOKEN_KEY) || sessionStorage.getItem(SESSION_TOKEN_KEY) || null;
  } catch {
    return null;
  }
};

export const setSessionToken = (token) => {
  try {
    if (token) {
      localStorage.setItem(SESSION_TOKEN_KEY, token);
      sessionStorage.setItem(SESSION_TOKEN_KEY, token);
    } else {
      localStorage.removeItem(SESSION_TOKEN_KEY);
      sessionStorage.removeItem(SESSION_TOKEN_KEY);
    }
  } catch (err) {
    console.error('Failed to access storage:', err);
  }
};

export const getCsrfToken = () => {
  try {
    return localStorage.getItem(CSRF_TOKEN_KEY) || sessionStorage.getItem(CSRF_TOKEN_KEY) || null;
  } catch {
    return null;
  }
};

export const setCsrfToken = (token) => {
  try {
    if (token) {
      localStorage.setItem(CSRF_TOKEN_KEY, token);
      sessionStorage.setItem(CSRF_TOKEN_KEY, token);
    } else {
      localStorage.removeItem(CSRF_TOKEN_KEY);
      sessionStorage.removeItem(CSRF_TOKEN_KEY);
    }
  } catch (err) {
    console.error('Failed to access storage:', err);
  }
};

export const clearCsrfToken = () => {
  try {
    localStorage.removeItem(CSRF_TOKEN_KEY);
    sessionStorage.removeItem(CSRF_TOKEN_KEY);
  } catch {
    // ignore
  }
};

export const clearSessionToken = () => {
  try {
    localStorage.removeItem(SESSION_TOKEN_KEY);
    sessionStorage.removeItem(SESSION_TOKEN_KEY);
    localStorage.removeItem(CSRF_TOKEN_KEY);
    sessionStorage.removeItem(CSRF_TOKEN_KEY);
    localStorage.removeItem(USER_DATA_KEY);
    sessionStorage.removeItem(USER_DATA_KEY);
  } catch (err) {
    console.error('Failed to clear storage:', err);
  }
};

export const getCachedUser = () => {
  try {
    const raw = localStorage.getItem(USER_DATA_KEY) || sessionStorage.getItem(USER_DATA_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
};

export const setCachedUser = (userData) => {
  try {
    if (userData) {
      localStorage.setItem(USER_DATA_KEY, JSON.stringify(userData));
      sessionStorage.setItem(USER_DATA_KEY, JSON.stringify(userData));
    } else {
      localStorage.removeItem(USER_DATA_KEY);
      sessionStorage.removeItem(USER_DATA_KEY);
    }
  } catch (err) {
    console.error('Failed to set cached user:', err);
  }
};

/**
 * Base fetch client for /api/admin/* endpoints.
 */
const API_BASE_STORAGE_KEY = 'playorder_api_base_url';

function _isSuspendedDefaultUrl(_url) {
  return false;
}

function resolveApiBaseUrl() {
  const envUrl = (import.meta?.env?.VITE_API_BASE_URL || import.meta?.env?.VITE_FALLBACK_API_BASE_URL || '').trim();
  if (envUrl && !_isSuspendedDefaultUrl(envUrl)) return envUrl.replace(/\/+$/, '');
  if (typeof window !== 'undefined') {
    try {
      const qs = new URLSearchParams(window.location?.search || '');
      let paramUrl = (qs.get('api_base') || '').trim();
      if (!paramUrl && document?.referrer) {
        try {
          const refUrl = new URL(document.referrer);
          paramUrl = (refUrl.searchParams.get('api_base') || '').trim();
        } catch {
          // Ignore invalid referrer
        }
      }
      if (paramUrl.toLowerCase() === 'reset' || paramUrl.toLowerCase() === 'clear') {
        localStorage.removeItem(API_BASE_STORAGE_KEY);
      } else if (/^https?:\/\//i.test(paramUrl)) {
        const cleaned = paramUrl.replace(/\/+$/, '');
        localStorage.setItem(API_BASE_STORAGE_KEY, cleaned);
        return cleaned;
      }
      const lsUrl = (localStorage.getItem(API_BASE_STORAGE_KEY) || '').trim();
      const isStaleTunnelOrLocal =
        /^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/i.test(lsUrl) ||
        /(\.share\.zrok\.io|\.trycloudflare\.com)/i.test(lsUrl);
      if (_isSuspendedDefaultUrl(lsUrl) || isStaleTunnelOrLocal) {
        localStorage.removeItem(API_BASE_STORAGE_KEY);
      } else if (/^https?:\/\//i.test(lsUrl)) {
        return lsUrl.replace(/\/+$/, '');
      }
    } catch {
      // Ignore storage/URL parse restrictions
    }
    const winUrl = (window.__PLAYORDER_API_BASE_URL__ || '').trim();
    if (winUrl && !_isSuspendedDefaultUrl(winUrl)) return winUrl.replace(/\/+$/, '');
    const meta = document?.querySelector?.('meta[name="api-base-url"]')?.getAttribute?.('content');
    if (meta && meta.trim() && !_isSuspendedDefaultUrl(meta)) return meta.trim().replace(/\/+$/, '');
    const host = (window.location?.hostname || '').toLowerCase();
    const path = (window.location?.pathname || '').toLowerCase();
    if (host === 'localhost' || host === '127.0.0.1') {
      return '';
    }
    if (
      host === 'hujkgfujg-playorderbot-admin.hf.space' ||
      host === 'hujkgfujg-playorderbot-admin.static.hf.space' ||
      ((host.endsWith('.hf.space') || host.endsWith('.static.hf.space')) && host.includes('playorderbot-admin')) ||
      ((host === 'huggingface.co' || host.endsWith('.huggingface.co')) && path.includes('/spaces/hujkgfujg/playorderbot-admin'))
    ) {
      return 'https://sheikh-ibrahim-playorderbot-client-dtku.onrender.com';
    }
  }
  return '';
}

export let API_BASE_URL = resolveApiBaseUrl();

export function getApiBaseUrl() {
  return API_BASE_URL;
}

export function setApiBaseUrl(newUrl) {
  let cleaned = String(newUrl || '').trim().replace(/\/+$/, '');
  if (cleaned && !/^https?:\/\//i.test(cleaned)) {
    cleaned = /^(localhost|127\.0\.0\.1)(:\d+)?$/i.test(cleaned)
      ? `http://${cleaned}`
      : `https://${cleaned}`;
  }
  if (typeof window !== 'undefined') {
    try {
      if (cleaned && /^https?:\/\//i.test(cleaned)) {
        localStorage.setItem(API_BASE_STORAGE_KEY, cleaned);
      } else {
        localStorage.removeItem(API_BASE_STORAGE_KEY);
      }
    } catch {
      // Ignore storage restrictions
    }
  }
  API_BASE_URL = cleaned && /^https?:\/\//i.test(cleaned) ? cleaned : resolveApiBaseUrl();
  return API_BASE_URL;
}

export async function checkBackendHealth(targetBaseUrl) {
  const base = String(targetBaseUrl ?? getApiBaseUrl() ?? '').trim().replace(/\/+$/, '');
  const healthUrl = base ? `${base}/health` : '/health';
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), 6000);
  try {
    const resp = await fetch(healthUrl, {
      method: 'GET',
      credentials: 'omit',
      signal: controller.signal,
    });
    if (!resp.ok) {
      return {
        ok: false,
        status: resp.status,
        url: healthUrl,
        message: `Backend responded with HTTP ${resp.status} at ${healthUrl}.`,
      };
    }
    return { ok: true, status: resp.status, url: healthUrl, message: 'Connected to backend.' };
  } catch (err) {
    const timedOut = err?.name === 'AbortError';
    return {
      ok: false,
      status: 0,
      url: healthUrl,
      message: timedOut
        ? `Health check timed out at ${healthUrl}. Check that the tunnel and bot are running.`
        : `Cannot reach backend at ${healthUrl}. Make sure your bot and HTTPS tunnel (if running on Termux) are active.`,
    };
  } finally {
    clearTimeout(timeoutId);
  }
}

export function resolveApiUrl(endpoint) {
  const base = getApiBaseUrl();
  if (!endpoint) return base || '';
  if (/^https?:\/\//i.test(endpoint)) return endpoint;
  const path = endpoint.startsWith('/') ? endpoint : `/api/admin/${endpoint}`;
  return base ? `${base}${path}` : path;
}

export async function apiClient(endpoint, options = {}) {
  const token = getSessionToken();
  const csrfToken = getCsrfToken();
  const method = (options.method || 'GET').toUpperCase();

  const headers = {
    'Content-Type': 'application/json',
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(csrfToken && ['POST', 'PUT', 'DELETE', 'PATCH'].includes(method) ? { 'X-CSRF-Token': csrfToken } : {}),
    ...(options.headers || {}),
  };

  const url = resolveApiUrl(endpoint);
  const timeoutMs = options.timeout || 25000;
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);
  const signal = options.signal || controller.signal;

  try {
    const response = await fetch(url, {
      credentials: options.credentials || (API_BASE_URL ? 'omit' : 'same-origin'),
      ...options,
      headers,
      signal,
    });

    // If session expired or unauthorized on protected route, clean up
    if (response.status === 401 && !url.includes('/auth/session') && !url.includes('/auth/password') && !url.includes('/auth/login') && !url.includes('/auth/recovery')) {
      clearSessionToken();
    }

    const data = await response.json().catch(() => ({}));

    // If second-layer password verification required, signal the app to show password gate
    if (response.status === 403 && data.error === 'password_verification_required') {
      try {
        window.dispatchEvent(new CustomEvent('admin:password_required'));
      } catch {
        // Safe no-op in non-browser or test runner environments
      }
    }

    if (!response.ok) {
      return {
        ok: false,
        status: response.status,
        error: data.error || 'request_failed',
        message: data.message || `Request failed with status ${response.status}`,
        data,
      };
    }

    return {
      ok: true,
      status: response.status,
      ...data,
    };
  } catch (error) {
    if (error?.name === 'AbortError') {
      return {
        ok: false,
        status: 0,
        error: 'timeout',
        message: 'Request timed out after 25 seconds. Please check your connection and retry.',
      };
    }
    const rawMsg = String(error?.message || '');
    const isUnreachable = rawMsg === 'Failed to fetch' || rawMsg.includes('NetworkError') || rawMsg.includes('fetch');
    const targetDesc = API_BASE_URL || (typeof window !== 'undefined' ? window.location.origin : 'backend server');
    return {
      ok: false,
      status: 0,
      error: 'network_error',
      message: isUnreachable
        ? `Cannot connect to backend API (${targetDesc}). Start your local bot (python bot.py) or update the Backend Server URL.`
        : (rawMsg || 'Network request failed'),
    };
  } finally {
    clearTimeout(timeoutId);
  }
}

/**
 * Helper to construct query string
 */
function buildQuery(params = {}) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') {
      q.append(k, String(v));
    }
  }
  const str = q.toString();
  return str ? `?${str}` : '';
}

/**
 * Authentication API methods
 */
export const authApi = {
  async getSession() {
    const res = await apiClient('/api/admin/auth/session', {
      method: 'GET',
    });
    if (res.ok && res.csrf_token) {
      setCsrfToken(res.csrf_token);
    }
    return res;
  },

  async login(username, password) {
    const res = await apiClient('/api/admin/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    });

    if (res.ok && res.session_token) {
      setSessionToken(res.session_token);
      if (res.csrf_token) {
        setCsrfToken(res.csrf_token);
      }
      if (res.user) {
        setCachedUser(res.user);
      }
    }

    return res;
  },

  async webLogin(password) {
    return this.login('', password);
  },

  async setup(username, password, confirmPassword) {
    const res = await apiClient('/api/admin/auth/setup', {
      method: 'POST',
      body: JSON.stringify({ username, password, confirm_password: confirmPassword }),
    });

    if (res.ok && res.session_token) {
      setSessionToken(res.session_token);
      if (res.csrf_token) {
        setCsrfToken(res.csrf_token);
      }
      if (res.user) {
        setCachedUser(res.user);
      }
    }

    return res;
  },

  async webSetup(password, confirmPassword) {
    return this.setup('admin', password, confirmPassword);
  },

  async createSession(initData) {
    const res = await apiClient('/api/admin/auth/session', {
      method: 'POST',
      body: JSON.stringify({ initData }),
    });

    if (res.ok && res.session_token) {
      setSessionToken(res.session_token);
      if (res.csrf_token) {
        setCsrfToken(res.csrf_token);
      }
      if (res.user) {
        setCachedUser(res.user);
      }
    }

    return res;
  },

  async requestRecovery(username) {
    return apiClient('/api/admin/auth/recovery/request', {
      method: 'POST',
      body: JSON.stringify({ username }),
    });
  },

  async verifyRecovery(username, code) {
    return apiClient('/api/admin/auth/recovery/verify', {
      method: 'POST',
      body: JSON.stringify({ username, code }),
    });
  },

  async resetPasswordWithRecovery(username, recoveryTokenOrCode, newPassword, confirmPassword) {
    const res = await apiClient('/api/admin/auth/recovery/reset', {
      method: 'POST',
      body: JSON.stringify({
        username,
        recovery_token: recoveryTokenOrCode,
        new_password: newPassword,
        confirm_password: confirmPassword,
      }),
    });
    clearSessionToken();
    return res;
  },

  async refreshSession() {
    const res = await apiClient('/api/admin/auth/refresh', {
      method: 'POST',
    });
    if (res.ok && res.csrf_token) {
      setCsrfToken(res.csrf_token);
    }
    return res;
  },

  async logout() {
    const res = await apiClient('/api/admin/auth/logout', {
      method: 'POST',
    });
    clearSessionToken();
    return res;
  },
};

/**
 * Second-Layer Admin Password Authentication API
 */
export const passwordApi = {
  async getStatus() {
    return apiClient('/api/admin/auth/password/status');
  },

  async setup(password, confirmPassword) {
    return apiClient('/api/admin/auth/password/setup', {
      method: 'POST',
      body: JSON.stringify({ password, confirm_password: confirmPassword }),
    });
  },

  async verify(password) {
    return apiClient('/api/admin/auth/password/verify', {
      method: 'POST',
      body: JSON.stringify({ password }),
    });
  },

  async change(currentPassword, newPassword, confirmPassword) {
    return apiClient('/api/admin/auth/password/change', {
      method: 'POST',
      body: JSON.stringify({
        current_password: currentPassword,
        new_password: newPassword,
        confirm_password: confirmPassword,
      }),
    });
  },
};

/**
 * Dashboard & Analytics API
 */
export const dashboardApi = {
  async getOverview(period = 'today') {
    return apiClient(`/api/admin/overview${buildQuery({ period })}`);
  },

  async getCharts(periodOrDays = 7) {
    const params = typeof periodOrDays === 'number'
      ? { days: periodOrDays, period: `${periodOrDays}d` }
      : { period: periodOrDays };
    return apiClient(`/api/admin/charts${buildQuery(params)}`);
  },

  async getRecentActivity(limit = 10) {
    return apiClient(`/api/admin/recent-activity${buildQuery({ limit })}`);
  },
};

/**
 * Order Management API
 */
export const ordersApi = {
  async list(params = {}) {
    return apiClient(`/api/admin/orders${buildQuery(params)}`);
  },

  async get(orderCode) {
    return apiClient(`/api/admin/orders/${encodeURIComponent(orderCode)}`);
  },

  async approve(orderCode, payload = {}) {
    return apiClient(`/api/admin/orders/${encodeURIComponent(orderCode)}/approve`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async reject(orderCode, payload = {}) {
    return apiClient(`/api/admin/orders/${encodeURIComponent(orderCode)}/reject`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async refund(orderCode, payload = {}) {
    return apiClient(`/api/admin/orders/${encodeURIComponent(orderCode)}/refund`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async reconcileRefunds() {
    return apiClient('/api/admin/orders/reconcile-refunds', {
      method: 'POST',
    });
  },
};

/**
 * User Management API
 */
export const usersApi = {
  async list(params = {}) {
    return apiClient(`/api/admin/users${buildQuery(params)}`);
  },

  async get(userId) {
    return apiClient(`/api/admin/users/${encodeURIComponent(userId)}`);
  },

  async getFullProfile(userId) {
    return apiClient(`/api/admin/users/${encodeURIComponent(userId)}/full-profile`);
  },

  async getOrders(userId, limit = 20) {
    return apiClient(`/api/admin/users/${encodeURIComponent(userId)}/orders${buildQuery({ limit })}`);
  },

  async getWithdrawals(userId, limit = 20) {
    return apiClient(`/api/admin/users/${encodeURIComponent(userId)}/withdrawals${buildQuery({ limit })}`);
  },

  async getTransactions(userId, limit = 20) {
    return apiClient(`/api/admin/users/${encodeURIComponent(userId)}/transactions${buildQuery({ limit })}`);
  },

  async setStatus(userId, payload = {}) {
    return apiClient(`/api/admin/users/${encodeURIComponent(userId)}/status`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async getStatus(userId) {
    return apiClient(`/api/admin/users/${encodeURIComponent(userId)}/status`);
  },

  async adjustBalance(userId, payload = {}) {
    return apiClient(`/api/admin/users/${encodeURIComponent(userId)}/balance-adjustment`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async getNotes(userId, params = {}) {
    return apiClient(`/api/admin/users/${encodeURIComponent(userId)}/notes${buildQuery(params)}`);
  },

  async addNote(userId, payload = {}) {
    return apiClient(`/api/admin/users/${encodeURIComponent(userId)}/notes`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },
};

/**
 * Withdrawal Management API
 */
export const withdrawalsApi = {
  async list(params = {}) {
    return apiClient(`/api/admin/withdrawals${buildQuery(params)}`);
  },

  async get(payoutCode) {
    return apiClient(`/api/admin/withdrawals/${encodeURIComponent(payoutCode)}`);
  },

  async approve(payoutCode, payload = {}) {
    return apiClient(`/api/admin/withdrawals/${encodeURIComponent(payoutCode)}/approve`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async reject(payoutCode, payload = {}) {
    return apiClient(`/api/admin/withdrawals/${encodeURIComponent(payoutCode)}/reject`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async markPaid(payoutCode, payload = {}) {
    return apiClient(`/api/admin/withdrawals/${encodeURIComponent(payoutCode)}/mark-paid`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async revealAccount(payoutCode) {
    return apiClient(`/api/admin/withdrawals/${encodeURIComponent(payoutCode)}/reveal-account`, {
      method: 'POST',
    });
  },
};

/**
 * Financial Double-Entry Ledger API (Phase 2, Milestone 2.4.2)
 * Strictly read-only access to immutable ledger transactions.
 */
export const ledgerApi = {
  async list(params = {}) {
    return apiClient(`/api/admin/ledger${buildQuery(params)}`);
  },

  async get(entryCode) {
    return apiClient(`/api/admin/ledger/${encodeURIComponent(entryCode)}`);
  },
};

/**
 * Authoritative Security & Audit Trail API (Phase 2, Milestone 2.4.2)
 * Strictly read-only access to PII-sanitized audit log events.
 */
export const auditApi = {
  async list(params = {}) {
    return apiClient(`/api/admin/audit-logs${buildQuery(params)}`);
  },

  async get(logId) {
    return apiClient(`/api/admin/audit-logs/${encodeURIComponent(logId)}`);
  },
};

/**
 * Dispute Management API (Phase 3, Milestone 3.2)
 */
export const disputesApi = {
  async list(params = {}) {
    return apiClient(`/api/admin/disputes${buildQuery(params)}`);
  },

  async get(disputeCode) {
    return apiClient(`/api/admin/disputes/${encodeURIComponent(disputeCode)}`);
  },

  async create(payload = {}) {
    return apiClient('/api/admin/disputes', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async updateStatus(disputeCode, payload = {}) {
    return apiClient(`/api/admin/disputes/${encodeURIComponent(disputeCode)}/status`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },
};


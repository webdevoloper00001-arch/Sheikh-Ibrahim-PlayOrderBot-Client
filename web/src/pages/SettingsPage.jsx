import React, { useState, useEffect, useMemo, useCallback } from 'react';
import {
  Sliders,
  Save,
  ShieldAlert,
  DollarSign,
  KeyRound,
  Lock,
  Eye,
  EyeOff,
  CheckCircle2,
  XCircle,
  RefreshCw,
  Clock,
  AlertTriangle,
  History,
  Check,
  Power,
  Layers,
  HelpCircle,
  Database,
  Download,
  Upload,
  Send,
} from 'lucide-react';
import { Card, CardHeader, CardBody } from '../components/common/Card';
import { Input } from '../components/common/Input';
import { Button } from '../components/common/Button';
import { Badge } from '../components/common/Badge';
import { AlertBanner } from '../components/common/AlertBanner';
import { Modal } from '../components/common/Modal';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { settingsApi } from '../api/settings';
import { passwordApi, getCachedUser, getSessionToken, getCsrfToken, resolveApiUrl, API_BASE_URL } from '../api/client';

export function SettingsPage() {
  const [activeTab, setActiveTab] = useState('settings'); // 'settings' | 'history' | 'security'
  const [settings, setSettings] = useState([]);
  const [editValues, setEditValues] = useState({});
  const [isLoading, setIsLoading] = useState(true);
  const [isSaving, setIsSaving] = useState(false);
  const [loadError, setLoadError] = useState(null);
  const [saveSuccess, setSaveSuccess] = useState(null);
  const [saveError, setSaveError] = useState(null);
  const [changeReason, setChangeReason] = useState('');

  // History state
  const [history, setHistory] = useState([]);
  const [isLoadingHistory, setIsLoadingHistory] = useState(false);

  // Critical Confirmation Modal state (for maintenance mode, etc.)
  const [confirmModal, setConfirmModal] = useState({
    isOpen: false,
    key: null,
    pendingValue: null,
    title: '',
    message: '',
  });

  // Password change state
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showCurrent, setShowCurrent] = useState(false);
  const [showNew, setShowNew] = useState(false);
  const [isChangingPassword, setIsChangingPassword] = useState(false);
  const [passwordSuccess, setPasswordSuccess] = useState(null);
  const [passwordError, setPasswordError] = useState(null);

  // Database Backup & Restore state
  const [isDownloadingBackup, setIsDownloadingBackup] = useState(false);
  const [isSendingTelegramBackup, setIsSendingTelegramBackup] = useState(false);
  const [isRestoringBackup, setIsRestoringBackup] = useState(false);
  const [restoreFile, setRestoreFile] = useState(null);
  const [backupSuccess, setBackupSuccess] = useState(null);
  const [backupError, setBackupError] = useState(null);

  // RBAC Resolution
  const sessionUser = getCachedUser();
  const effectiveRole = useMemo(() => {
    if (sessionUser && sessionUser.role) {
      return String(sessionUser.role).toLowerCase().replace(/[\s-]/g, '_');
    }
    return 'super_admin';
  }, [sessionUser]);

  const isSuperAdmin = true;
  const isAuditor = false;
  const isSupportAgent = false;
  const canEdit = true;

  // Load Settings from API
  const fetchSettings = useCallback(async () => {
    setIsLoading(true);
    setLoadError(null);
    try {
      const res = await settingsApi.get();
      if (res && res.success && Array.isArray(res.settings)) {
        const seen = new Set();
        const unique = [];
        const initialMap = {};
        const UNWANTED_SETTINGS_KEYS = new Set([
          'default_reward_bdt_paisa',
          'default_order_reward_paisa',
          'default_usd_bdt_rate',
        ]);
        res.settings.forEach((s) => {
          if (s && s.key && !seen.has(s.key) && !UNWANTED_SETTINGS_KEYS.has(s.key)) {
            seen.add(s.key);
            unique.push(s);
            initialMap[s.key] = s.value;
          }
        });
        setSettings(unique);
        setEditValues(initialMap);
      } else {
        setLoadError(res?.message || 'Failed to load live bot settings.');
      }
    } catch (err) {
      setLoadError(err?.message || 'Network error fetching settings.');
    } finally {
      setIsLoading(false);
    }
  }, []);

  // Load History from API
  const fetchHistory = useCallback(async () => {
    setIsLoadingHistory(true);
    try {
      const res = await settingsApi.getHistory();
      if (res && res.success && Array.isArray(res.history)) {
        setHistory(res.history);
      }
    } catch (err) {
      console.warn('Failed to load settings audit history:', err);
    } finally {
      setIsLoadingHistory(false);
    }
  }, []);

  useEffect(() => {
    fetchSettings();
  }, [fetchSettings]);

  useEffect(() => {
    if (activeTab === 'history') {
      fetchHistory();
    }
  }, [activeTab, fetchHistory]);

  // Compute dirty changes
  const hasChanges = useMemo(() => {
    for (const s of settings) {
      if (editValues[s.key] !== undefined && String(editValues[s.key]) !== String(s.value)) {
        return true;
      }
    }
    return false;
  }, [settings, editValues]);

  const changedCount = useMemo(() => {
    let count = 0;
    for (const s of settings) {
      if (editValues[s.key] !== undefined && String(editValues[s.key]) !== String(s.value)) {
        count++;
      }
    }
    return count;
  }, [settings, editValues]);

  // Handle Input Changes
  const handleValueChange = (key, val) => {
    if (!canEdit) return;
    setEditValues((prev) => ({
      ...prev,
      [key]: val,
    }));
  };

  // Toggle boolean setting
  const handleToggle = (key) => {
    if (!canEdit) return;
    const currentVal = editValues[key] === 'true' || editValues[key] === true;
    const nextVal = !currentVal;

    // Maintenance mode prompt
    if (key === 'maintenance_mode' && nextVal === true) {
      setConfirmModal({
        isOpen: true,
        key: 'maintenance_mode',
        pendingValue: 'true',
        title: 'Enable Maintenance Mode?',
        message: 'Enabling maintenance mode immediately suspends order submissions and withdrawal requests for regular users with a maintenance notice.',
      });
      return;
    }

    handleValueChange(key, nextVal ? 'true' : 'false');
  };

  // Confirm modal action
  const handleConfirmModal = () => {
    if (confirmModal.key) {
      handleValueChange(confirmModal.key, confirmModal.pendingValue);
    }
    setConfirmModal({ isOpen: false, key: null, pendingValue: null, title: '', message: '' });
  };

  // Save all modified settings
  const handleSaveSettings = async () => {
    if (!canEdit || !hasChanges) return;

    setIsSaving(true);
    setSaveSuccess(null);
    setSaveError(null);

    const changedMap = {};
    for (const s of settings) {
      if (editValues[s.key] !== undefined && String(editValues[s.key]) !== String(s.value)) {
        changedMap[s.key] = editValues[s.key];
      }
    }

    try {
      const res = await settingsApi.update(changedMap, undefined, changeReason || 'Admin Control Center update');
      if (res && res.success) {
        setSaveSuccess(res.message || 'Settings updated successfully and applied to runtime.');
        setChangeReason('');
        await fetchSettings();
      } else {
        setSaveError(res?.message || 'Failed to update settings.');
      }
    } catch (err) {
      setSaveError(err?.message || 'Network error updating settings.');
    } finally {
      setIsSaving(false);
    }
  };

  // Reset unsaved edits
  const handleReset = () => {
    const initialMap = {};
    settings.forEach((s) => {
      initialMap[s.key] = s.value;
    });
    setEditValues(initialMap);
    setSaveError(null);
  };

  // Group settings by category
  const categories = useMemo(() => {
    const map = {
      general: { title: 'General Bot Configuration', subtitle: 'Bot name, interface language, and registration availability', items: [] },
      operations: { title: 'Operations & Availability', subtitle: 'Control bot availability, maintenance status, and submission guards', items: [] },
      features: { title: 'Operational Feature Flags', subtitle: 'Enable or disable modular client capabilities', items: [] },
      orders: { title: 'Order & Verification Settings', subtitle: 'Google Play auto-verification and user submission velocity bounds', items: [] },
      limits: { title: 'Financial Withdrawal Limits', subtitle: 'Paisa bounds per single withdrawal request (100 paisa = 1.00 BDT)', items: [] },
      rates: { title: 'Reward Rates & Exchange Ratios', subtitle: 'Cash rewards, GPC/Coupon pricing rates, and Binance conversion', items: [] },
      notifications: { title: 'Notification & Alert Settings', subtitle: 'Telegram alerts and channel dispatch preferences', items: [] },
      system: { title: 'System & Security Settings', subtitle: 'Security session timeouts, lockout limits, and fixed business rules', items: [] },
    };

    const seenKeys = new Set();
    settings.forEach((s) => {
      if (!s || !s.key || seenKeys.has(s.key)) return;
      seenKeys.add(s.key);
      const cat = map[s.category] ? s.category : 'system';
      map[cat].items.push(s);
    });

    return map;
  }, [settings]);

  // Password Strength & Form Validation
  const hasMinLength = newPassword.length >= 12;
  const isDifferent = newPassword.length > 0 && newPassword !== currentPassword;
  const classCount = [
    /[a-z]/.test(newPassword),
    /[A-Z]/.test(newPassword),
    /[0-9]/.test(newPassword),
    /[^a-zA-Z0-9]/.test(newPassword),
  ].filter(Boolean).length;
  const hasComplexity = classCount >= 3;
  const passwordsMatch = newPassword.length > 0 && newPassword === confirmPassword;
  const isFormValid = currentPassword.trim() && hasMinLength && isDifferent && hasComplexity && passwordsMatch;

  const handleDownloadBackup = async () => {
    setIsDownloadingBackup(true);
    setBackupError(null);
    setBackupSuccess(null);
    try {
      const token = getSessionToken();
      const resp = await fetch(resolveApiUrl('/api/admin/database/backup'), {
        method: 'GET',
        credentials: API_BASE_URL ? 'omit' : 'same-origin',
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!resp.ok) {
        const errText = await resp.text();
        throw new Error(errText || `Backup download failed (${resp.status})`);
      }
      const blob = await resp.blob();
      const disp = resp.headers.get('Content-Disposition') || '';
      const match = disp.match(/filename="([^"]+)"/i);
      const filename = match ? match[1] : `playorderbot-backup-${new Date().toISOString().slice(0, 10)}.db`;
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(url);
      setBackupSuccess(`Downloaded full database backup (${filename}).`);
    } catch (err) {
      setBackupError(err.message || 'Failed to download database backup.');
    } finally {
      setIsDownloadingBackup(false);
    }
  };

  const handleSendTelegramBackup = async () => {
    setIsSendingTelegramBackup(true);
    setBackupError(null);
    setBackupSuccess(null);
    try {
      const token = getSessionToken();
      const csrfToken = getCsrfToken();
      const resp = await fetch(resolveApiUrl('/api/admin/database/telegram-backup'), {
        method: 'POST',
        credentials: API_BASE_URL ? 'omit' : 'same-origin',
        headers: {
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...(csrfToken ? { 'X-CSRF-Token': csrfToken } : {}),
        },
      });
      const data = await resp.json();
      if (!resp.ok || !data.success) {
        throw new Error(data.message || 'Failed to send backup to Telegram admins.');
      }
      setBackupSuccess(data.message || 'Database backup sent to Telegram admins.');
    } catch (err) {
      setBackupError(err.message || 'Failed to send backup to Telegram admins.');
    } finally {
      setIsSendingTelegramBackup(false);
    }
  };

  const handleRestoreBackup = async () => {
    if (!restoreFile) {
      setBackupError('Please select a .db or .json backup file first.');
      return;
    }
    setIsRestoringBackup(true);
    setBackupError(null);
    setBackupSuccess(null);
    try {
      const token = getSessionToken();
      const csrfToken = getCsrfToken();
      let uploadPayload = restoreFile;
      let uploadFilename = restoreFile.name || 'backup.db';
      try {
        if (
          typeof CompressionStream !== 'undefined' &&
          !uploadFilename.toLowerCase().endsWith('.gz')
        ) {
          const compressedStream = restoreFile.stream().pipeThrough(new CompressionStream('gzip'));
          const compressedBlob = await new Response(compressedStream).blob();
          if (compressedBlob.size > 0 && compressedBlob.size < restoreFile.size) {
            uploadPayload = compressedBlob;
            uploadFilename = `${uploadFilename}.gz`;
          }
        }
      } catch {
        // Fallback to uncompressed file upload if browser CompressionStream fails
      }
      const fd = new FormData();
      fd.append('file', uploadPayload, uploadFilename);
      const restoreUrl = resolveApiUrl('/api/admin/database/restore');
      const fetchOpts = {
        method: 'POST',
        credentials: API_BASE_URL ? 'omit' : 'same-origin',
        headers: {
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...(csrfToken ? { 'X-CSRF-Token': csrfToken } : {}),
        },
        body: fd,
      };
      let resp;
      try {
        resp = await fetch(restoreUrl, fetchOpts);
      } catch (netErr) {
        // Warm up sleeping backend (e.g. Render free tier cold start) and retry once
        await fetch(resolveApiUrl('/health'), { credentials: 'omit' }).catch(() => {});
        try {
          resp = await fetch(restoreUrl, fetchOpts);
        } catch (retryErr) {
          throw new Error(
            'Cannot reach backend server (it may be waking up or timed out during upload). Please wait 20-30 seconds and try again.'
          );
        }
      }
      const rawText = await resp.text();
      let data = {};
      try {
        data = rawText ? JSON.parse(rawText) : {};
      } catch {
        data = { success: false, message: rawText || `Database restore failed (HTTP ${resp.status}).` };
      }
      if (!resp.ok || !data.success) {
        throw new Error(data.message || 'Database restore failed.');
      }
      setRestoreFile(null);
      setBackupSuccess(
        `Database restored successfully (${data.restored_rows || 0} records). Pre-restore safety snapshot saved.`
      );
      await fetchSettings();
    } catch (err) {
      setBackupError(err.message || 'Database restore failed.');
    } finally {
      setIsRestoringBackup(false);
    }
  };

  const handleChangePassword = async (e) => {
    e.preventDefault();
    if (!isFormValid) return;

    setIsChangingPassword(true);
    setPasswordSuccess(null);
    setPasswordError(null);

    try {
      const res = await passwordApi.change(currentPassword, newPassword, confirmPassword);
      if (res.ok) {
        setPasswordSuccess(res.message || 'Admin password updated successfully. Other active sessions revoked.');
        setCurrentPassword('');
        setNewPassword('');
        setConfirmPassword('');
      } else {
        setPasswordError(res.message || 'Failed to update admin password.');
      }
    } catch (err) {
      setPasswordError(err?.message || 'Network error updating password.');
    } finally {
      setIsChangingPassword(false);
    }
  };

  const getRuntimeBadge = (behavior, isReadOnly) => {
    if (isReadOnly) {
      return (
        <Badge variant="neutral" size="sm">
          Fixed Rule
        </Badge>
      );
    }
    if (behavior === 'runtime_dynamic') {
      return (
        <Badge variant="success" size="sm" dot>
          Live Dynamic
        </Badge>
      );
    }
    if (behavior === 'restart_required') {
      return (
        <Badge variant="warning" size="sm">
          Restart Required
        </Badge>
      );
    }
    return (
      <Badge variant="neutral" size="sm">
        Deployment Fixed
      </Badge>
    );
  };

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <h2 className="text-xl font-bold text-slate-900 tracking-tight">System & Bot Settings</h2>
            <Badge variant={isSuperAdmin ? 'primary' : 'warning'} size="sm">
              {isSuperAdmin ? 'Super Admin Mode' : `${effectiveRole.toUpperCase()} (View-Only)`}
            </Badge>
          </div>
          <p className="text-xs text-slate-500 mt-1">
            Configure live operational thresholds, reward rates, maintenance mode, and authentication credentials.
          </p>
        </div>

        {activeTab === 'settings' && canEdit && (
          <div className="flex items-center gap-2">
            {hasChanges && (
              <Button size="sm" variant="ghost" onClick={handleReset} disabled={isSaving}>
                Discard
              </Button>
            )}
            <Button
              size="sm"
              variant="success"
              icon={Save}
              onClick={handleSaveSettings}
              isLoading={isSaving}
              disabled={!hasChanges}
            >
              Save {changedCount > 0 ? `(${changedCount})` : ''} Changes
            </Button>
          </div>
        )}
      </div>

      {/* RBAC Informational Banner */}
      {!canEdit && (
        <AlertBanner
          variant="info"
          title="View-Only Mode Active"
          message="You are viewing system configuration with read-only permissions. Modifying operational settings, feature flags, or financial thresholds requires Super Administrator authorization."
        />
      )}

      {/* Save Alerts */}
      {saveSuccess && (
        <AlertBanner
          variant="success"
          title="Settings Successfully Updated"
          message={saveSuccess}
          onClose={() => setSaveSuccess(null)}
        />
      )}
      {saveError && (
        <AlertBanner
          variant="error"
          title="Failed to Update Settings"
          message={saveError}
          onClose={() => setSaveError(null)}
        />
      )}
      {loadError && (
        <AlertBanner
          variant="error"
          title="Error Loading Settings"
          message={loadError}
          onClose={() => setLoadError(null)}
        />
      )}

      {/* Tab Navigation */}
      <div className="flex border-b border-slate-200 gap-6">
        <button
          onClick={() => setActiveTab('settings')}
          className={`pb-3 text-xs font-semibold flex items-center gap-2 transition-colors border-b-2 -mb-px ${
            activeTab === 'settings'
              ? 'border-brand-600 text-brand-600'
              : 'border-transparent text-slate-500 hover:text-slate-800'
          }`}
        >
          <Sliders className="w-4 h-4" />
          Live Bot Settings
        </button>

        <button
          onClick={() => setActiveTab('history')}
          className={`pb-3 text-xs font-semibold flex items-center gap-2 transition-colors border-b-2 -mb-px ${
            activeTab === 'history'
              ? 'border-brand-600 text-brand-600'
              : 'border-transparent text-slate-500 hover:text-slate-800'
          }`}
        >
          <History className="w-4 h-4" />
          Settings Audit History
        </button>

        <button
          onClick={() => setActiveTab('security')}
          className={`pb-3 text-xs font-semibold flex items-center gap-2 transition-colors border-b-2 -mb-px ${
            activeTab === 'security'
              ? 'border-brand-600 text-brand-600'
              : 'border-transparent text-slate-500 hover:text-slate-800'
          }`}
        >
          <KeyRound className="w-4 h-4" />
          Administrator Password Security
        </button>
      </div>

      {/* TAB 1: Live Bot Settings */}
      {activeTab === 'settings' && (
        <>
          {isLoading ? (
            <div className="py-16 flex flex-col items-center justify-center">
              <LoadingSpinner size="lg" />
              <p className="text-xs text-slate-500 mt-3 font-medium">Loading authoritative system settings...</p>
            </div>
          ) : (
            <div className="space-y-6">
              {/* Change Reason Input (when changes are staged) */}
              {hasChanges && canEdit && (
                <div className="p-4 bg-amber-50/80 rounded-xl border border-amber-200/80 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                  <div className="flex items-center gap-2 text-amber-800">
                    <AlertTriangle className="w-4 h-4 shrink-0 text-amber-600" />
                    <span className="text-xs font-medium">
                      You have <strong>{changedCount}</strong> unsaved setting {changedCount === 1 ? 'change' : 'changes'}. Provide an audit reason before saving:
                    </span>
                  </div>
                  <div className="flex items-center gap-2 sm:w-1/2">
                    <input
                      type="text"
                      value={changeReason}
                      onChange={(e) => setChangeReason(e.target.value)}
                      placeholder="e.g. Updating holiday exchange rate"
                      className="w-full text-xs rounded-lg border border-amber-300 px-3 py-1.5 focus:outline-none focus:ring-2 focus:ring-amber-400 bg-white"
                    />
                  </div>
                </div>
              )}

              <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                {/* 0. General Bot Configuration */}
                {categories.general?.items?.length > 0 && (
                  <Card className="md:col-span-2">
                    <CardHeader
                      title={categories.general.title}
                      subtitle={categories.general.subtitle}
                    />
                    <CardBody className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                      {categories.general.items.map((item) => {
                        const isToggle = item.data_type === 'boolean';
                        const isChecked = editValues[item.key] === 'true' || editValues[item.key] === true;
                        const hasAllowed = Array.isArray(item.allowed_values) && item.allowed_values.length > 0;

                        if (isToggle) {
                          return (
                            <div
                              key={item.key}
                              className="flex items-center justify-between p-3.5 rounded-xl border border-slate-200 hover:border-slate-300 transition-colors bg-white"
                            >
                              <div className="space-y-0.5 max-w-[70%]">
                                <div className="flex items-center gap-2">
                                  <h4 className="text-xs font-bold text-slate-900">{item.display_name}</h4>
                                  {getRuntimeBadge(item.runtime_behavior, item.is_read_only)}
                                </div>
                                <p className="text-[11px] text-slate-500 leading-relaxed">{item.description}</p>
                              </div>
                              <button
                                type="button"
                                onClick={() => handleToggle(item.key)}
                                disabled={!canEdit || item.is_read_only}
                                className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-brand-500 focus:ring-offset-2 ${
                                  isChecked ? 'bg-brand-600' : 'bg-slate-300'
                                } ${!canEdit || item.is_read_only ? 'opacity-50 cursor-not-allowed' : ''}`}
                              >
                                <span
                                  className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-lg ring-0 transition duration-200 ease-in-out ${
                                    isChecked ? 'translate-x-5' : 'translate-x-0'
                                  }`}
                                />
                              </button>
                            </div>
                          );
                        }

                        return (
                          <div key={item.key} className="space-y-1.5 p-3.5 rounded-xl border border-slate-200 bg-white">
                            <div className="flex items-center justify-between gap-2">
                              <label className="text-xs font-bold text-slate-900 flex items-center gap-2">
                                {item.display_name}
                                {getRuntimeBadge(item.runtime_behavior, item.is_read_only)}
                              </label>
                            </div>
                            {hasAllowed ? (
                              <select
                                disabled={!canEdit || item.is_read_only}
                                value={editValues[item.key] || item.default || ''}
                                onChange={(e) => handleValueChange(item.key, e.target.value)}
                                className="w-full text-xs rounded-lg border border-slate-300 px-3 py-2 bg-white focus:outline-none focus:ring-2 focus:ring-brand-200 disabled:bg-slate-100 disabled:text-slate-500"
                              >
                                {item.allowed_values.map((opt) => (
                                  <option key={opt} value={opt}>
                                    {opt === 'bn' ? 'Bengali' : opt === 'en' ? 'English (EN)' : opt}
                                  </option>
                                ))}
                              </select>
                            ) : (
                              <div className="relative">
                                <input
                                  type="text"
                                  disabled={!canEdit || item.is_read_only}
                                  value={editValues[item.key] || ''}
                                  onChange={(e) => handleValueChange(item.key, e.target.value)}
                                  className={`w-full text-xs rounded-lg border px-3 py-2 focus:outline-none ${
                                    item.is_read_only
                                      ? 'bg-slate-200/60 border-slate-300 text-slate-600 font-medium cursor-not-allowed'
                                      : 'bg-white border-slate-300 focus:ring-2 focus:ring-brand-200'
                                  }`}
                                />
                                {item.is_read_only && (
                                  <Lock className="w-3.5 h-3.5 text-slate-400 absolute right-3 top-2.5" />
                                )}
                              </div>
                            )}
                            <p className="text-[11px] text-slate-500">{item.description}</p>
                          </div>
                        );
                      })}
                    </CardBody>
                  </Card>
                )}

                {/* 1. Operations & Availability */}
                {categories.operations?.items?.length > 0 && (
                  <Card>
                    <CardHeader
                      title={categories.operations.title}
                      subtitle="Control bot availability, maintenance status, and submission guards"
                    />
                    <CardBody className="space-y-4">
                      {categories.operations.items.map((item) => {
                        const isChecked = editValues[item.key] === 'true' || editValues[item.key] === true;
                        return (
                          <div
                            key={item.key}
                            className="flex items-center justify-between p-3.5 rounded-xl border border-slate-200 hover:border-slate-300 transition-colors bg-white"
                          >
                            <div className="space-y-0.5 max-w-[70%]">
                              <div className="flex items-center gap-2">
                                <h4 className="text-xs font-bold text-slate-900">{item.display_name}</h4>
                                {getRuntimeBadge(item.runtime_behavior, item.is_read_only)}
                              </div>
                              <p className="text-[11px] text-slate-500 leading-relaxed">{item.description}</p>
                              {item.updated_at && (
                                <p className="text-[10px] text-slate-400">
                                  Updated: {item.updated_at} by {item.updated_by}
                                </p>
                              )}
                            </div>
                            <button
                              type="button"
                              onClick={() => handleToggle(item.key)}
                              disabled={!canEdit || item.is_read_only}
                              className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-brand-500 focus:ring-offset-2 ${
                                isChecked ? 'bg-brand-600' : 'bg-slate-300'
                              } ${!canEdit || item.is_read_only ? 'opacity-50 cursor-not-allowed' : ''}`}
                            >
                              <span
                                className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-lg ring-0 transition duration-200 ease-in-out ${
                                  isChecked ? 'translate-x-5' : 'translate-x-0'
                                }`}
                              />
                            </button>
                          </div>
                        );
                      })}
                    </CardBody>
                  </Card>
                )}

                {/* 2. Feature Flags */}
                {categories.features?.items?.length > 0 && (
                  <Card>
                    <CardHeader
                      title={categories.features.title}
                      subtitle="Enable or disable modular client capabilities"
                    />
                    <CardBody className="space-y-4">
                      {categories.features.items.map((item) => {
                        const isChecked = editValues[item.key] === 'true' || editValues[item.key] === true;
                        return (
                          <div
                            key={item.key}
                            className="flex items-center justify-between p-3.5 rounded-xl border border-slate-200 hover:border-slate-300 transition-colors bg-white"
                          >
                            <div className="space-y-0.5 max-w-[70%]">
                              <div className="flex items-center gap-2">
                                <h4 className="text-xs font-bold text-slate-900">{item.display_name}</h4>
                                {getRuntimeBadge(item.runtime_behavior, item.is_read_only)}
                              </div>
                              <p className="text-[11px] text-slate-500 leading-relaxed">{item.description}</p>
                              {item.updated_at && (
                                <p className="text-[10px] text-slate-400">
                                  Updated: {item.updated_at} by {item.updated_by}
                                </p>
                              )}
                            </div>
                            <button
                              type="button"
                              onClick={() => handleToggle(item.key)}
                              disabled={!canEdit || item.is_read_only}
                              className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-brand-500 focus:ring-offset-2 ${
                                isChecked ? 'bg-brand-600' : 'bg-slate-300'
                              } ${!canEdit || item.is_read_only ? 'opacity-50 cursor-not-allowed' : ''}`}
                            >
                              <span
                                className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-lg ring-0 transition duration-200 ease-in-out ${
                                  isChecked ? 'translate-x-5' : 'translate-x-0'
                                }`}
                              />
                            </button>
                          </div>
                        );
                      })}
                    </CardBody>
                  </Card>
                )}

                {/* 2b. Order & Verification Settings */}
                {categories.orders?.items?.length > 0 && (
                  <Card>
                    <CardHeader
                      title={categories.orders.title}
                      subtitle={categories.orders.subtitle}
                    />
                    <CardBody className="space-y-4">
                      {categories.orders.items.map((item) => {
                        const isToggle = item.data_type === 'boolean';
                        const isChecked = editValues[item.key] === 'true' || editValues[item.key] === true;

                        if (isToggle) {
                          return (
                            <div
                              key={item.key}
                              className="flex items-center justify-between p-3.5 rounded-xl border border-slate-200 hover:border-slate-300 transition-colors bg-white"
                            >
                              <div className="space-y-0.5 max-w-[70%]">
                                <div className="flex items-center gap-2">
                                  <h4 className="text-xs font-bold text-slate-900">{item.display_name}</h4>
                                  {getRuntimeBadge(item.runtime_behavior, item.is_read_only)}
                                </div>
                                <p className="text-[11px] text-slate-500 leading-relaxed">{item.description}</p>
                              </div>
                              <button
                                type="button"
                                onClick={() => handleToggle(item.key)}
                                disabled={!canEdit || item.is_read_only}
                                className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-brand-500 focus:ring-offset-2 ${
                                  isChecked ? 'bg-brand-600' : 'bg-slate-300'
                                } ${!canEdit || item.is_read_only ? 'opacity-50 cursor-not-allowed' : ''}`}
                              >
                                <span
                                  className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-lg ring-0 transition duration-200 ease-in-out ${
                                    isChecked ? 'translate-x-5' : 'translate-x-0'
                                  }`}
                                />
                              </button>
                            </div>
                          );
                        }

                        return (
                          <div key={item.key} className="space-y-1.5 p-3 rounded-xl border border-slate-200 bg-slate-50/50">
                            <div className="flex items-center justify-between">
                              <label className="text-xs font-bold text-slate-900 flex items-center gap-2">
                                {item.display_name}
                                {getRuntimeBadge(item.runtime_behavior, item.is_read_only)}
                              </label>
                            </div>
                            <input
                              type="number"
                              disabled={!canEdit || item.is_read_only}
                              value={editValues[item.key] || ''}
                              onChange={(e) => handleValueChange(item.key, e.target.value)}
                              className="w-full text-xs rounded-lg border border-slate-300 px-3 py-2 bg-white focus:outline-none focus:ring-2 focus:ring-brand-200 disabled:bg-slate-100 disabled:text-slate-500"
                            />
                            <p className="text-[11px] text-slate-500">{item.description}</p>
                          </div>
                        );
                      })}
                    </CardBody>
                  </Card>
                )}

                {/* 2c. Notification & Alert Settings */}
                {categories.notifications?.items?.length > 0 && (
                  <Card>
                    <CardHeader
                      title={categories.notifications.title}
                      subtitle={categories.notifications.subtitle}
                    />
                    <CardBody className="space-y-4">
                      {categories.notifications.items.map((item) => {
                        const isToggle = item.data_type === 'boolean';
                        const isChecked = editValues[item.key] === 'true' || editValues[item.key] === true;

                        return (
                          <div
                            key={item.key}
                            className="flex items-center justify-between p-3.5 rounded-xl border border-slate-200 hover:border-slate-300 transition-colors bg-white"
                          >
                            <div className="space-y-0.5 max-w-[70%]">
                              <div className="flex items-center gap-2">
                                <h4 className="text-xs font-bold text-slate-900">{item.display_name}</h4>
                                {getRuntimeBadge(item.runtime_behavior, item.is_read_only)}
                              </div>
                              <p className="text-[11px] text-slate-500 leading-relaxed">{item.description}</p>
                            </div>
                            {isToggle ? (
                              <button
                                type="button"
                                onClick={() => handleToggle(item.key)}
                                disabled={!canEdit || item.is_read_only}
                                className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-brand-500 focus:ring-offset-2 ${
                                  isChecked ? 'bg-brand-600' : 'bg-slate-300'
                                } ${!canEdit || item.is_read_only ? 'opacity-50 cursor-not-allowed' : ''}`}
                              >
                                <span
                                  className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-lg ring-0 transition duration-200 ease-in-out ${
                                    isChecked ? 'translate-x-5' : 'translate-x-0'
                                  }`}
                                />
                              </button>
                            ) : (
                              <input
                                type="text"
                                disabled={!canEdit || item.is_read_only}
                                value={editValues[item.key] || ''}
                                onChange={(e) => handleValueChange(item.key, e.target.value)}
                                className="w-1/3 text-xs rounded-lg border border-slate-300 px-3 py-1.5 bg-white"
                              />
                            )}
                          </div>
                        );
                      })}
                    </CardBody>
                  </Card>
                )}

                {/* 3. Financial Withdrawal Limits */}
                {categories.limits?.items?.length > 0 && (
                  <Card>
                    <CardHeader
                      title={categories.limits.title}
                      subtitle="Paisa bounds per single withdrawal request (100 paisa = 1.00 BDT)"
                    />
                    <CardBody className="space-y-4">
                      {categories.limits.items.map((item) => {
                        const paisaVal = parseInt(editValues[item.key] || '0', 10);
                        const bdtVal = (paisaVal / 100).toFixed(2);
                        return (
                          <div key={item.key} className="space-y-1.5 p-3 rounded-xl border border-slate-200 bg-slate-50/50">
                            <div className="flex items-center justify-between">
                              <label className="text-xs font-bold text-slate-900 flex items-center gap-2">
                                {item.display_name}
                                {getRuntimeBadge(item.runtime_behavior, item.is_read_only)}
                              </label>
                              <span className="text-xs font-semibold text-brand-700 bg-brand-50 px-2 py-0.5 rounded-md border border-brand-200">
                                ৳ {bdtVal} BDT
                              </span>
                            </div>
                            <input
                              type="number"
                              disabled={!canEdit || item.is_read_only}
                              value={editValues[item.key] || ''}
                              onChange={(e) => handleValueChange(item.key, e.target.value)}
                              className="w-full text-xs rounded-lg border border-slate-300 px-3 py-2 bg-white focus:outline-none focus:ring-2 focus:ring-brand-200 disabled:bg-slate-100 disabled:text-slate-500"
                            />
                            <p className="text-[11px] text-slate-500">{item.description}</p>
                          </div>
                        );
                      })}
                    </CardBody>
                  </Card>
                )}

                {/* 4. Rates & Exchange Ratios */}
                {categories.rates?.items?.length > 0 && (
                  <Card>
                    <CardHeader
                      title={categories.rates.title}
                      subtitle="Cash rewards, GPC/Coupon pricing rates, and Binance conversion"
                    />
                    <CardBody className="space-y-4">
                      {categories.rates.items.map((item) => {
                        const isPaisa = item.key.endsWith('_paisa');
                        const isBinanceRate = item.key === 'binance_usdt_bdt_rate';
                        const numRate = parseFloat(editValues[item.key] || '0');
                        const displayEquiv = isPaisa
                          ? `(৳ ${(parseInt(editValues[item.key] || '0', 10) / 100).toFixed(2)} BDT)`
                          : isBinanceRate && numRate > 0
                          ? `1 USDT = ৳ ${numRate.toFixed(2)} BDT`
                          : '';

                        return (
                          <div key={item.key} className="space-y-1.5 p-3 rounded-xl border border-slate-200 bg-slate-50/50">
                            <div className="flex items-center justify-between">
                              <label className="text-xs font-bold text-slate-900 flex items-center gap-2">
                                {item.display_name}
                                {getRuntimeBadge(item.runtime_behavior, item.is_read_only)}
                              </label>
                              {displayEquiv && (
                                <span className={`text-xs font-semibold px-2 py-0.5 rounded-md border ${isBinanceRate ? 'text-amber-800 bg-amber-50 border-amber-200' : 'text-emerald-700 bg-emerald-50 border-emerald-200'}`}>
                                  {displayEquiv}
                                </span>
                              )}
                            </div>
                            <input
                              type="number"
                              step={item.data_type === 'float' ? '0.01' : '1'}
                              disabled={!canEdit || item.is_read_only}
                              value={editValues[item.key] || ''}
                              onChange={(e) => handleValueChange(item.key, e.target.value)}
                              className="w-full text-xs rounded-lg border border-slate-300 px-3 py-2 bg-white focus:outline-none focus:ring-2 focus:ring-brand-200 disabled:bg-slate-100 disabled:text-slate-500"
                            />
                            <p className="text-[11px] text-slate-500">{item.description}</p>
                          </div>
                        );
                      })}
                    </CardBody>
                  </Card>
                )}

                {/* 5. System, Security & Fixed Rules */}
                {categories.system?.items?.length > 0 && (
                  <Card className="md:col-span-2">
                    <CardHeader
                      title={categories.system.title}
                      subtitle="Security session timeouts, lockout limits, and fixed business rules"
                    />
                    <CardBody>
                      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
                        {categories.system.items.map((item) => (
                          <div
                            key={item.key}
                            className={`space-y-2 p-3.5 rounded-xl border ${
                              item.is_read_only ? 'bg-slate-100/70 border-slate-300/80' : 'bg-white border-slate-200'
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-xs font-bold text-slate-900 truncate">{item.display_name}</span>
                              {getRuntimeBadge(item.runtime_behavior, item.is_read_only)}
                            </div>
                            <div className="relative">
                              <input
                                type={item.data_type === 'integer' || item.data_type === 'float' ? 'number' : 'text'}
                                disabled={!canEdit || item.is_read_only}
                                value={editValues[item.key] || ''}
                                onChange={(e) => handleValueChange(item.key, e.target.value)}
                                className={`w-full text-xs rounded-lg border px-3 py-2 focus:outline-none ${
                                  item.is_read_only
                                    ? 'bg-slate-200/60 border-slate-300 text-slate-600 font-medium cursor-not-allowed'
                                    : 'bg-white border-slate-300 focus:ring-2 focus:ring-brand-200'
                                }`}
                              />
                              {item.is_read_only && (
                                <Lock className="w-3.5 h-3.5 text-slate-400 absolute right-3 top-2.5" />
                              )}
                            </div>
                            <p className="text-[11px] text-slate-500 line-clamp-2">{item.description}</p>
                          </div>
                        ))}
                      </div>
                    </CardBody>
                  </Card>
                )}
              </div>
            </div>
          )}

          {/* Database Backup & Restore Card */}
          <Card>
            <CardHeader
              title="Database Backup & Restore"
              subtitle="Download a consistent full snapshot, dispatch a backup to Telegram Admins, or restore safely with a pre-restore safety snapshot"
            />
            <CardBody className="space-y-4">
              {backupSuccess && (
                <AlertBanner
                  variant="success"
                  title="Backup Operation Complete"
                  message={backupSuccess}
                  onClose={() => setBackupSuccess(null)}
                />
              )}
              {backupError && (
                <AlertBanner
                  variant="error"
                  title="Backup Operation Failed"
                  message={backupError}
                  onClose={() => setBackupError(null)}
                />
              )}

              <div className="flex flex-wrap items-center gap-3">
                <Button
                  size="sm"
                  icon={Download}
                  onClick={() => {
                    window.open(
                      'https://huggingface.co/datasets/hujkgfujg/Sheikh-Ibrahim-PlayOrderBot-Client/resolve/main/playorderbot_backup.sqlite.gz',
                      '_blank',
                      'noopener,noreferrer'
                    );
                  }}
                >
                  Download from Hugging Face (0 MB Render)
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  icon={Download}
                  onClick={handleDownloadBackup}
                  isLoading={isDownloadingBackup}
                >
                  Download Full Backup (Render)
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  icon={Send}
                  onClick={handleSendTelegramBackup}
                  isLoading={isSendingTelegramBackup}
                >
                  Send Backup to Telegram Admins
                </Button>
              </div>
              <p className="text-[11px] text-slate-500">
                Tip: <strong>Download from Hugging Face</strong> downloads <code>playorderbot_backup.sqlite.gz</code> straight to your device with 0 MB Render bandwidth (make sure you are signed into Hugging Face in this browser).
              </p>

              <div className="p-3.5 rounded-xl border border-slate-200 bg-slate-50/70 space-y-3">
                <div className="flex items-center gap-2">
                  <Database className="w-4 h-4 text-slate-600" />
                  <h4 className="text-xs font-bold text-slate-900">Restore Backup</h4>
                </div>
                <p className="text-[11px] text-slate-500">
                  Upload a valid <code>.db</code> or <code>.json</code> backup snapshot. The system verifies file integrity and saves a pre-restore safety snapshot before restoring records.
                </p>
                <div className="flex flex-wrap items-center gap-3">
                  <input
                    type="file"
                    accept=".db,.sqlite,.json"
                    onChange={(e) => setRestoreFile(e.target.files?.[0] || null)}
                    className="text-xs text-slate-600 file:mr-3 file:py-1.5 file:px-3 file:rounded-lg file:border file:border-slate-300 file:text-xs file:font-medium file:bg-white file:text-slate-700 hover:file:bg-slate-50"
                  />
                  <Button
                    size="sm"
                    variant="secondary"
                    icon={Upload}
                    onClick={handleRestoreBackup}
                    isLoading={isRestoringBackup}
                    disabled={!restoreFile}
                  >
                    Restore Backup
                  </Button>
                </div>
              </div>
            </CardBody>
          </Card>
        </>
      )}

      {/* TAB 2: Settings Audit History */}
      {activeTab === 'history' && (
        <Card>
          <CardHeader
            title="Institutional Settings Audit Trail"
            subtitle="Chronological audit records for all live configuration and rate adjustments"
          />
          <CardBody>
            <div className="flex justify-end mb-4">
              <Button
                size="sm"
                variant="ghost"
                icon={RefreshCw}
                onClick={fetchHistory}
                isLoading={isLoadingHistory}
              >
                Refresh Log
              </Button>
            </div>

            {isLoadingHistory ? (
              <div className="py-12 flex justify-center">
                <LoadingSpinner size="md" />
              </div>
            ) : history.length === 0 ? (
              <div className="py-12 text-center text-slate-400 text-xs">
                No setting changes recorded yet in the audit trail.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs border-collapse">
                  <thead>
                    <tr className="border-b border-slate-200 bg-slate-50 text-slate-600 font-semibold">
                      <th className="py-2.5 px-3">Timestamp</th>
                      <th className="py-2.5 px-3">Setting Key</th>
                      <th className="py-2.5 px-3">Actor</th>
                      <th className="py-2.5 px-3">Previous Value</th>
                      <th className="py-2.5 px-3">New Value</th>
                      <th className="py-2.5 px-3">Reason</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {history.map((h, idx) => {
                      const details = h.raw_details || h.details || {};
                      const settingKey = details.setting_key || h.entity_id || 'setting';
                      const prevVal = details.previous_value ?? '—';
                      const newVal = details.new_value ?? '—';
                      const reason = details.reason || '—';

                      return (
                        <tr key={h.id || idx} className="hover:bg-slate-50/80 transition-colors">
                          <td className="py-2.5 px-3 text-slate-500 whitespace-nowrap">{h.created_at || '—'}</td>
                          <td className="py-2.5 px-3 font-semibold text-slate-800">{settingKey}</td>
                          <td className="py-2.5 px-3 text-slate-600">
                            <span className="font-mono text-[11px] bg-slate-100 px-1.5 py-0.5 rounded border border-slate-200">
                              {h.actor_id || h.actor_telegram_id || 'System'}
                            </span>
                          </td>
                          <td className="py-2.5 px-3 font-mono text-slate-500 line-through">{String(prevVal)}</td>
                          <td className="py-2.5 px-3 font-mono text-emerald-700 font-semibold">{String(newVal)}</td>
                          <td className="py-2.5 px-3 text-slate-600">{reason}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </CardBody>
        </Card>
      )}

      {/* TAB 3: Administrator Password Security (Existing form preserved) */}
      {activeTab === 'security' && (
        <Card>
          <CardHeader
            title="Administrator Password Security"
            subtitle="Manage your second-layer authentication password. Changing password revokes all other active sessions."
          />
          <CardBody className="space-y-4">
            {passwordSuccess && (
              <AlertBanner
                variant="success"
                title="Password Updated"
                message={passwordSuccess}
                onClose={() => setPasswordSuccess(null)}
              />
            )}
            {passwordError && (
              <AlertBanner
                variant="error"
                title="Security Update Failed"
                message={passwordError}
                onClose={() => setPasswordError(null)}
              />
            )}

            <form onSubmit={handleChangePassword} className="space-y-4 max-w-xl">
              <div className="space-y-1">
                <label className="block text-xs font-medium text-slate-700">Current Password</label>
                <div className="relative">
                  <input
                    type={showCurrent ? 'text' : 'password'}
                    value={currentPassword}
                    onChange={(e) => setCurrentPassword(e.target.value)}
                    placeholder="Enter current admin password"
                    disabled={isChangingPassword}
                    className="w-full text-sm rounded-lg border border-slate-300 px-3 py-2 pr-10 focus:outline-none focus:ring-2 focus:ring-brand-200 focus:border-brand-500 disabled:bg-slate-50"
                  />
                  <button
                    type="button"
                    onClick={() => setShowCurrent(!showCurrent)}
                    className="absolute inset-y-0 right-0 pr-3 flex items-center text-slate-400 hover:text-slate-600"
                  >
                    {showCurrent ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div className="space-y-1">
                  <label className="block text-xs font-medium text-slate-700">New Password</label>
                  <div className="relative">
                    <input
                      type={showNew ? 'text' : 'password'}
                      value={newPassword}
                      onChange={(e) => setNewPassword(e.target.value)}
                      placeholder="Min 12 characters"
                      disabled={isChangingPassword}
                      className="w-full text-sm rounded-lg border border-slate-300 px-3 py-2 pr-10 focus:outline-none focus:ring-2 focus:ring-brand-200 focus:border-brand-500 disabled:bg-slate-50"
                    />
                    <button
                      type="button"
                      onClick={() => setShowNew(!showNew)}
                      className="absolute inset-y-0 right-0 pr-3 flex items-center text-slate-400 hover:text-slate-600"
                    >
                      {showNew ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                    </button>
                  </div>
                </div>

                <div className="space-y-1">
                  <label className="block text-xs font-medium text-slate-700">Confirm New Password</label>
                  <input
                    type={showNew ? 'text' : 'password'}
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    placeholder="Re-type new password"
                    disabled={isChangingPassword}
                    className="w-full text-sm rounded-lg border border-slate-300 px-3 py-2 focus:outline-none focus:ring-2 focus:ring-brand-200 focus:border-brand-500 disabled:bg-slate-50"
                  />
                </div>
              </div>

              {/* Requirement Checklist */}
              <div className="p-3 bg-slate-50 rounded-xl border border-slate-200/80 space-y-1 text-[11px]">
                <p className="font-semibold text-slate-700 mb-0.5">Password Policy:</p>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                  <div className="flex items-center gap-1.5">
                    {hasMinLength ? (
                      <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
                    ) : (
                      <XCircle className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                    )}
                    <span className={hasMinLength ? 'text-emerald-800 font-medium' : 'text-slate-500'}>
                      At least 12 characters ({newPassword.length}/12)
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {hasComplexity ? (
                      <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
                    ) : (
                      <XCircle className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                    )}
                    <span className={hasComplexity ? 'text-emerald-800 font-medium' : 'text-slate-500'}>
                      At least 3 character classes ({classCount}/3)
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {isDifferent ? (
                      <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
                    ) : (
                      <XCircle className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                    )}
                    <span className={isDifferent ? 'text-emerald-800 font-medium' : 'text-slate-500'}>
                      Different from current password
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {passwordsMatch ? (
                      <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
                    ) : (
                      <XCircle className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                    )}
                    <span className={passwordsMatch ? 'text-emerald-800 font-medium' : 'text-slate-500'}>
                      Passwords match
                    </span>
                  </div>
                </div>
              </div>

              <Button
                type="submit"
                size="sm"
                isLoading={isChangingPassword}
                disabled={!isFormValid}
                icon={KeyRound}
              >
                Update Admin Password
              </Button>
            </form>
          </CardBody>
        </Card>
      )}

      {/* Critical Action Confirmation Modal */}
      <Modal
        isOpen={confirmModal.isOpen}
        onClose={() => setConfirmModal({ isOpen: false, key: null, pendingValue: null, title: '', message: '' })}
        title={confirmModal.title}
        footer={
          <div className="flex justify-end gap-2">
            <Button
              size="sm"
              variant="ghost"
              onClick={() =>
                setConfirmModal({ isOpen: false, key: null, pendingValue: null, title: '', message: '' })
              }
            >
              Cancel
            </Button>
            <Button size="sm" variant="danger" onClick={handleConfirmModal}>
              Confirm Action
            </Button>
          </div>
        }
      >
        <div className="flex items-start gap-3 py-2">
          <AlertTriangle className="w-5 h-5 text-amber-600 shrink-0 mt-0.5" />
          <p className="text-xs text-slate-600 leading-relaxed">{confirmModal.message}</p>
        </div>
      </Modal>
    </div>
  );
}

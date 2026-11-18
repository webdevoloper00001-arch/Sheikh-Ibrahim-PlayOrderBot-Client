import React, { useState, useEffect } from 'react';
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
  Clock,
  Calendar,
  AlertCircle,
  RefreshCw,
} from 'lucide-react';
import { Card, CardHeader, CardBody } from '../components/common/Card';
import { Input } from '../components/common/Input';
import { Button } from '../components/common/Button';
import { AlertBanner } from '../components/common/AlertBanner';
import { passwordApi, settingsApi } from '../api/client';

export function SettingsPage() {
  const [minWithdrawal, setMinWithdrawal] = useState('100');
  const [maxWithdrawal, setMaxWithdrawal] = useState('25000');
  const [maintenanceMode, setMaintenanceMode] = useState(false);

  // Common Purchase Start Date/Time State
  const [purchaseStartTime, setPurchaseStartTime] = useState(null);
  const [loadingStartTime, setLoadingStartTime] = useState(false);
  const [initializingStartTime, setInitializingStartTime] = useState(false);
  const [startTimeSuccess, setStartTimeSuccess] = useState(null);
  const [startTimeError, setStartTimeError] = useState(null);

  // Password change state
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showCurrent, setShowCurrent] = useState(false);
  const [showNew, setShowNew] = useState(false);
  const [isChangingPassword, setIsChangingPassword] = useState(false);
  const [passwordSuccess, setPasswordSuccess] = useState(null);
  const [passwordError, setPasswordError] = useState(null);

  const fetchPurchaseStartTime = async () => {
    setLoadingStartTime(true);
    try {
      const res = await settingsApi.getPurchaseStartTime();
      if (res.ok) {
        setPurchaseStartTime(res);
      } else {
        setStartTimeError(res.message || 'Failed to load purchase start date/time');
      }
    } catch (err) {
      setStartTimeError(err?.message || 'Network error fetching purchase start time');
    } finally {
      setLoadingStartTime(false);
    }
  };

  useEffect(() => {
    fetchPurchaseStartTime();
  }, []);

  const handleInitPurchaseStartTime = async () => {
    if (purchaseStartTime?.is_locked) return;
    const confirmed = window.confirm(
      'Are you sure you want to permanently initialize the Common Purchase Start Date/Time to 17 November 2026, 01:00 PM (Asia/Dhaka)?\n\nOnce initialized, this setting is PERMANENTLY LOCKED and cannot be edited, overwritten, reset, or deleted.'
    );
    if (!confirmed) return;

    setInitializingStartTime(true);
    setStartTimeSuccess(null);
    setStartTimeError(null);

    try {
      const res = await settingsApi.initPurchaseStartTime({
        iso_timestamp: '2026-11-17T13:00:00+06:00',
      });
      if (res.ok) {
        setStartTimeSuccess(res.message || 'Common purchase start date/time initialized and permanently locked.');
        setPurchaseStartTime(res);
      } else {
        setStartTimeError(res.message || 'Failed to initialize common purchase start date/time.');
        await fetchPurchaseStartTime();
      }
    } catch (err) {
      setStartTimeError(err?.message || 'Network error initializing purchase start time.');
    } finally {
      setInitializingStartTime(false);
    }
  };

  // Strength validation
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

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight">System & Bot Settings</h2>
          <p className="text-xs text-slate-500 mt-1">Configure operational rules, withdrawal bounds, security credentials, and maintenance modes.</p>
        </div>
        <Button size="sm" icon={Save}>Save Settings</Button>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        {/* Common Purchase Start Date/Time Card (One-Time Global Cutoff) */}
        <Card className="md:col-span-2">
          <CardHeader
            title="Common Purchase Start Date/Time"
            subtitle="Authoritative global cutoff applying to all countries & currencies (USA - USD, UK - GBP, Hong Kong - HKD, Switzerland - CHF)."
          />
          <CardBody className="space-y-4">
            {startTimeSuccess && (
              <AlertBanner
                variant="success"
                title="Purchase Start Time Initialized"
                message={startTimeSuccess}
                onClose={() => setStartTimeSuccess(null)}
              />
            )}
            {startTimeError && (
              <AlertBanner
                variant="error"
                title="Configuration Error"
                message={startTimeError}
                onClose={() => setStartTimeError(null)}
              />
            )}

            {loadingStartTime ? (
              <div className="py-6 flex items-center justify-center text-xs text-slate-500 gap-2">
                <RefreshCw className="w-4 h-4 animate-spin text-brand-600" />
                Loading purchase cutoff configuration...
              </div>
            ) : purchaseStartTime?.is_locked ? (
              <div className="space-y-4">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 p-3 bg-slate-50 rounded-xl border border-slate-200">
                  <div className="flex items-center gap-2">
                    <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-emerald-100 text-emerald-800 border border-emerald-300">
                      <Lock className="w-3.5 h-3.5" /> Permanently Locked
                    </span>
                    <span className="text-xs text-slate-600 font-medium">Setting key: <code className="text-[11px] bg-slate-200/80 px-1.5 py-0.5 rounded">common_purchase_start_time</code></span>
                  </div>
                  <span className="text-[11px] text-slate-500">Enforced globally across all 4 countries</span>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  <div className="p-3 bg-white rounded-xl border border-slate-200 space-y-1">
                    <div className="flex items-center gap-1.5 text-xs text-slate-500 font-medium">
                      <Calendar className="w-3.5 h-3.5 text-brand-600" />
                      <span>Asia/Dhaka Time</span>
                    </div>
                    <p className="text-sm font-bold text-slate-900">
                      {purchaseStartTime.dhaka_timestamp || '17 November 2026, 01:00 PM (+06:00)'}
                    </p>
                  </div>

                  <div className="p-3 bg-white rounded-xl border border-slate-200 space-y-1">
                    <div className="flex items-center gap-1.5 text-xs text-slate-500 font-medium">
                      <Clock className="w-3.5 h-3.5 text-slate-600" />
                      <span>UTC Equivalent</span>
                    </div>
                    <p className="text-sm font-bold text-slate-900">
                      {purchaseStartTime.utc_timestamp || '2026-11-17 07:00:00Z'}
                    </p>
                  </div>

                  <div className="p-3 bg-white rounded-xl border border-slate-200 space-y-1">
                    <div className="flex items-center gap-1.5 text-xs text-slate-500 font-medium">
                      <Lock className="w-3.5 h-3.5 text-emerald-600" />
                      <span>ISO 8601 Format</span>
                    </div>
                    <p className="text-xs font-mono font-semibold text-slate-800 truncate" title={purchaseStartTime.iso_timestamp}>
                      {purchaseStartTime.iso_timestamp || '2026-11-17T13:00:00+06:00'}
                    </p>
                  </div>
                </div>

                <div className="p-3.5 bg-emerald-50/50 rounded-xl border border-emerald-200/70 space-y-1.5 text-xs text-emerald-950">
                  <div className="flex items-center gap-2 font-semibold text-emerald-900">
                    <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
                    <span>Authoritative Purchase Verification Active</span>
                  </div>
                  <ul className="list-disc list-inside space-y-1 text-[11px] text-emerald-900/90 pl-1">
                    <li>Orders with Google Play purchase timestamp on or before this cutoff will be rejected (<strong>PURCHASE_BEFORE_COMMON_START</strong>).</li>
                    <li>Orders purchased after this start time must still pass the independent 30-day eligibility check (<strong>ORDER_EXPIRED</strong>).</li>
                    <li>This setting was permanently locked upon initialization and cannot be modified, reset, or overwritten by any user or API.</li>
                  </ul>
                </div>
              </div>
            ) : (
              <div className="space-y-4">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 p-3 bg-amber-50 rounded-xl border border-amber-200">
                  <div className="flex items-center gap-2">
                    <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-amber-100 text-amber-800 border border-amber-300">
                      <AlertCircle className="w-3.5 h-3.5" /> Unconfigured
                    </span>
                    <span className="text-xs text-amber-900 font-medium">One-Time Initialization Required</span>
                  </div>
                  <span className="text-[11px] text-amber-800">Order submissions are currently blocked</span>
                </div>

                <div className="p-3.5 bg-slate-50 rounded-xl border border-slate-200 space-y-2 text-xs">
                  <p className="font-semibold text-slate-800">Intended Global Start Date/Time:</p>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-slate-700">
                    <div><strong>Asia/Dhaka:</strong> 17 November 2026, 01:00 PM (+06:00)</div>
                    <div><strong>UTC:</strong> 2026-11-17 07:00:00Z</div>
                  </div>
                  <p className="text-[11px] text-slate-500 pt-1">
                    This single timestamp applies across all supported countries (USA, UK, Hong Kong, Switzerland).
                    Once initialized, backend permanently locks this setting against all future modifications.
                  </p>
                </div>

                <div className="flex items-center gap-3 pt-1">
                  <Button
                    size="sm"
                    icon={Lock}
                    onClick={handleInitPurchaseStartTime}
                    isLoading={initializingStartTime}
                  >
                    Initialize & Lock Permanently
                  </Button>
                  <span className="text-[11px] text-slate-500">
                    Irreversible action: Cannot be undone or reset.
                  </span>
                </div>
              </div>
            )}
          </CardBody>
        </Card>

        <Card>
          <CardHeader title="Withdrawal Limits" subtitle="Minimum and maximum threshold per transaction in BDT" />
          <CardBody className="space-y-4">
            <Input
              label="Minimum Withdrawal (BDT)"
              type="number"
              value={minWithdrawal}
              onChange={(e) => setMinWithdrawal(e.target.value)}
            />
            <Input
              label="Maximum Single Withdrawal (BDT)"
              type="number"
              value={maxWithdrawal}
              onChange={(e) => setMaxWithdrawal(e.target.value)}
            />
          </CardBody>
        </Card>

        <Card>
          <CardHeader title="System Availability" subtitle="Control bot accessibility" />
          <CardBody className="space-y-4">
            <div className="flex items-center justify-between p-3 rounded-lg border border-slate-200">
              <div>
                <h4 className="text-sm font-semibold text-slate-900">Maintenance Mode</h4>
                <p className="text-xs text-slate-500">Temporarily suspend order processing for updates.</p>
              </div>
              <input
                type="checkbox"
                checked={maintenanceMode}
                onChange={(e) => setMaintenanceMode(e.target.checked)}
                className="w-4 h-4 text-brand-600 rounded focus:ring-brand-500"
              />
            </div>
          </CardBody>
        </Card>

        {/* Change Admin Password Card */}
        <Card className="md:col-span-2">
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
      </div>
    </div>
  );
}

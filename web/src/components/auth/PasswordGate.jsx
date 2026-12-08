import React, { useState, useEffect, useCallback } from 'react';
import { passwordApi, authApi, getApiBaseUrl, setApiBaseUrl, checkBackendHealth } from '../../api/client';
import { Button } from '../common/Button';
import { AlertBanner } from '../common/AlertBanner';
import {
  Lock,
  Shield,
  KeyRound,
  Eye,
  EyeOff,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  ArrowLeft,
  Send,
  UserCheck,
} from 'lucide-react';

export function PasswordGate({
  onUnlocked,
  onLogout,
  adminUser,
  onLogin,
  onSetup,
  onRequestRecovery,
  onVerifyRecovery,
  onResetPassword,
}) {
  const [viewMode, setViewMode] = useState('login'); // 'login' | 'setup' | 'recovery_request' | 'recovery_verify'
  const [statusLoading, setStatusLoading] = useState(true);
  const [isConfigured, setIsConfigured] = useState(true);
  const [lockoutRemaining, setLockoutRemaining] = useState(0);

  // Form states
  const [identifier, setIdentifier] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [confirmPassword, setConfirmPassword] = useState('');
  const [recoveryCode, setRecoveryCode] = useState('');
  const [recoveryToken, setRecoveryToken] = useState(null);

  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState(null);
  const [successMessage, setSuccessMessage] = useState(null);
  const [apiServerInput, setApiServerInput] = useState(() => getApiBaseUrl() || '');
  const [showApiConfig, setShowApiConfig] = useState(false);

  // Check password configuration and lockout status on mount
  const checkStatus = useCallback(async () => {
    setStatusLoading(true);
    setErrorMessage(null);
    try {
      const res = await passwordApi.getStatus();
      if (res.ok) {
        setIsConfigured(Boolean(res.configured));
        if (!res.configured) {
          setViewMode('setup');
        }
        if (res.locked && res.retry_after > 0) {
          setLockoutRemaining(res.retry_after);
        } else {
          setLockoutRemaining(0);
        }
      } else if (res.error === 'network_error' || res.status === 0) {
        setShowApiConfig(true);
        setErrorMessage(res.message);
      }
    } catch {
      // Safe fallback
    } finally {
      setStatusLoading(false);
    }
  }, []);

  useEffect(() => {
    checkStatus();
  }, [checkStatus]);

  // Lockout countdown timer
  useEffect(() => {
    if (lockoutRemaining <= 0) return;
    const interval = setInterval(() => {
      setLockoutRemaining((prev) => {
        if (prev <= 1) {
          clearInterval(interval);
          checkStatus();
          return 0;
        }
        return prev - 1;
      });
    }, 1000);
    return () => clearInterval(interval);
  }, [lockoutRemaining, checkStatus]);

  // Password strength checklist rules
  const targetPassword = viewMode === 'setup' || viewMode === 'recovery_verify' ? password : '';
  const hasMinLength = targetPassword.length >= 12;
  const hasDiversity = new Set(targetPassword).size >= 4;
  const classCount = [
    /[a-z]/.test(targetPassword),
    /[A-Z]/.test(targetPassword),
    /[0-9]/.test(targetPassword),
    /[^a-zA-Z0-9]/.test(targetPassword),
  ].filter(Boolean).length;
  const hasComplexity = classCount >= 3;
  const passwordsMatch = targetPassword.length > 0 && targetPassword === confirmPassword;
  const isSetupValid = hasMinLength && hasDiversity && hasComplexity && passwordsMatch;

  // Handle Login
  const handleLogin = async (e) => {
    e.preventDefault();
    if (!password || lockoutRemaining > 0) return;

    setIsSubmitting(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const loginFn = onLogin || authApi.login;
      const res = await loginFn(identifier, password);
      if (res.ok && res.authenticated) {
        setSuccessMessage('Administrator authenticated successfully!');
        setTimeout(() => {
          if (onUnlocked) onUnlocked();
        }, 300);
      } else {
        if (res.error === 'network_error' || res.status === 0) {
          setShowApiConfig(true);
        }
        if (res.retry_after) {
          setLockoutRemaining(res.retry_after);
        }
        setErrorMessage(res.message || 'Login failed. Please check your credentials.');
      }
    } catch (err) {
      setErrorMessage(err?.message || 'Network error during login.');
    } finally {
      setIsSubmitting(false);
    }
  };

  // Handle First-time Setup
  const handleSetup = async (e) => {
    e.preventDefault();
    if (!isSetupValid) return;

    setIsSubmitting(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const setupFn = onSetup || authApi.setup;
      const res = await setupFn(identifier || 'admin', password, confirmPassword);
      if (res.ok && res.authenticated) {
        setIsConfigured(true);
        setSuccessMessage('Admin credentials initialized and session unlocked!');
        setTimeout(() => {
          if (onUnlocked) onUnlocked();
        }, 400);
      } else {
        setErrorMessage(res.message || 'Setup failed.');
      }
    } catch (err) {
      setErrorMessage(err?.message || 'Network error during setup.');
    } finally {
      setIsSubmitting(false);
    }
  };

  // Handle Recovery Request
  const handleRequestRecovery = async (e) => {
    e.preventDefault();
    setIsSubmitting(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const reqFn = onRequestRecovery || authApi.requestRecovery;
      const res = await reqFn(identifier || 'admin');
      if (res.ok) {
        setSuccessMessage(res.message || 'Recovery code sent to your private Telegram chat.');
        setViewMode('recovery_verify');
      } else {
        if (res.retry_after) {
          setLockoutRemaining(res.retry_after);
        }
        setErrorMessage(res.message || 'Could not send recovery code.');
      }
    } catch (err) {
      setErrorMessage(err?.message || 'Network error sending recovery code.');
    } finally {
      setIsSubmitting(false);
    }
  };

  // Handle Recovery Verify & Reset
  const handleResetPassword = async (e) => {
    e.preventDefault();
    if (!recoveryCode || !isSetupValid) return;

    setIsSubmitting(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const resetFn = onResetPassword || authApi.resetPasswordWithRecovery;
      const res = await resetFn(
        identifier || 'admin',
        recoveryToken || recoveryCode,
        password,
        confirmPassword,
      );
      if (res.ok) {
        setSuccessMessage('Password reset successfully! Please log in with your new password.');
        setPassword('');
        setConfirmPassword('');
        setRecoveryCode('');
        setViewMode('login');
      } else {
        setErrorMessage(res.message || 'Password reset failed.');
      }
    } catch (err) {
      setErrorMessage(err?.message || 'Network error during password reset.');
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-white rounded-2xl shadow-elevated border border-slate-200/80 p-6 sm:p-8 space-y-6">
        {/* Header Icon & Title */}
        <div className="text-center space-y-2">
          <div className="mx-auto w-12 h-12 rounded-2xl bg-brand-600 text-white flex items-center justify-center shadow-md shadow-brand-500/20">
            {viewMode === 'recovery_request' || viewMode === 'recovery_verify' ? (
              <KeyRound className="w-6 h-6" />
            ) : viewMode === 'setup' ? (
              <UserCheck className="w-6 h-6" />
            ) : (
              <Shield className="w-6 h-6" />
            )}
          </div>
          <h1 className="text-xl font-bold text-slate-900 tracking-tight">
            {viewMode === 'setup'
              ? 'Initialize Admin Credentials'
              : viewMode === 'recovery_request'
              ? 'Password Recovery'
              : viewMode === 'recovery_verify'
              ? 'Verify Code & Set Password'
              : 'Admin Control Center'}
          </h1>
          <p className="text-xs text-slate-500">
            {viewMode === 'setup'
              ? 'Create a master password for persistent Admin access.'
              : viewMode === 'recovery_request'
              ? 'Receive a one-time code in your private Telegram chat.'
              : viewMode === 'recovery_verify'
              ? 'Enter the 6-digit code received via Telegram.'
              : 'Sign in with your Admin Username/ID and Password.'}
          </p>
        </div>

        {/* Lockout Warning */}
        {lockoutRemaining > 0 && (
          <AlertBanner
            variant="warning"
            title="Temporary Access Lockout"
            message={`Too many failed attempts. Please wait ${lockoutRemaining}s before retrying.`}
          />
        )}

        {/* Error / Success Feedback */}
        {errorMessage && (
          <AlertBanner variant="error" title="Action Failed" message={errorMessage} />
        )}
        {successMessage && (
          <AlertBanner variant="success" title="Success" message={successMessage} />
        )}

        {/* Backend Server URL Configuration (auto-opens if unreachable or toggled) */}
        <div className="text-right">
          <button
            type="button"
            onClick={() => setShowApiConfig((prev) => !prev)}
            className="text-[11px] font-medium text-slate-500 hover:text-slate-700 hover:underline"
          >
            {showApiConfig ? 'Hide Backend Server Settings' : 'Backend Server URL'}
          </button>
        </div>
        {showApiConfig && (
          <div className="p-3 bg-slate-50 border border-slate-200 rounded-xl space-y-2">
            <label className="block text-[11px] font-semibold text-slate-700 uppercase tracking-wider">
              Backend API URL
            </label>
            <div className="flex gap-2">
              <input
                type="text"
                value={apiServerInput}
                onChange={(e) => setApiServerInput(e.target.value)}
                placeholder="http://127.0.0.1:8080 or https://..."
                className="flex-1 px-3 py-1.5 bg-white border border-slate-200 rounded-lg text-xs focus:outline-none focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500"
              />
              <Button
                type="button"
                variant="secondary"
                onClick={async () => {
                  setErrorMessage(null);
                  setSuccessMessage(null);
                  const updated = setApiBaseUrl(apiServerInput);
                  setApiServerInput(updated);
                  const health = await checkBackendHealth(updated);
                  if (!health.ok) {
                    setErrorMessage(health.message);
                    return;
                  }
                  setSuccessMessage(`Backend connected (${updated || 'same-origin'}).`);
                  await checkStatus();
                }}
              >
                Connect
              </Button>
            </div>
            <p className="text-[11px] text-slate-500">
              Active target: <code className="text-slate-700">{getApiBaseUrl() || 'same-origin'}</code>
            </p>
            <p className="text-[11px] text-slate-500">
              Running bot on Termux? Start <code className="text-slate-700">cloudflared tunnel --url http://127.0.0.1:8080</code> on Termux and paste the <code className="text-slate-700">https://...trycloudflare.com</code> URL above.
            </p>
          </div>
        )}

        {/* =================================================================== */}
        {/* VIEW 1: LOGIN                                                       */}
        {/* =================================================================== */}
        {viewMode === 'login' && (
          <form onSubmit={handleLogin} className="space-y-4">
            <div>
              <label className="block text-xs font-semibold text-slate-700 uppercase tracking-wider mb-1.5">
                Admin Username or Telegram ID
              </label>
              <input
                type="text"
                value={identifier}
                onChange={(e) => setIdentifier(e.target.value)}
                placeholder="e.g. admin or 99887766"
                disabled={isSubmitting || lockoutRemaining > 0}
                className="w-full px-3.5 py-2.5 bg-slate-50/50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500 transition-colors"
              />
            </div>

            <div>
              <div className="flex items-center justify-between mb-1.5">
                <label className="block text-xs font-semibold text-slate-700 uppercase tracking-wider">
                  Admin Password
                </label>
                <button
                  type="button"
                  onClick={() => {
                    setErrorMessage(null);
                    setSuccessMessage(null);
                    setViewMode('recovery_request');
                  }}
                  className="text-xs text-brand-600 hover:text-brand-700 font-medium hover:underline"
                >
                  Forgot Password?
                </button>
              </div>
              <div className="relative">
                <input
                  type={showPassword ? 'text' : 'password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter admin password"
                  disabled={isSubmitting || lockoutRemaining > 0}
                  className="w-full px-3.5 py-2.5 bg-slate-50/50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500 transition-colors pr-10"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword(!showPassword)}
                  className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600"
                >
                  {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
            </div>

            <Button
              type="submit"
              fullWidth
              size="md"
              loading={isSubmitting}
              disabled={!password || lockoutRemaining > 0}
              icon={Lock}
            >
              Sign In to Admin Panel
            </Button>
          </form>
        )}

        {/* =================================================================== */}
        {/* VIEW 2: FIRST-TIME SETUP                                            */}
        {/* =================================================================== */}
        {viewMode === 'setup' && (
          <form onSubmit={handleSetup} className="space-y-4">
            <div>
              <label className="block text-xs font-semibold text-slate-700 uppercase tracking-wider mb-1.5">
                Admin Username or Telegram ID
              </label>
              <input
                type="text"
                value={identifier}
                onChange={(e) => setIdentifier(e.target.value)}
                placeholder="e.g. admin or 99887766"
                disabled={isSubmitting}
                className="w-full px-3.5 py-2.5 bg-slate-50/50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500 transition-colors"
              />
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 uppercase tracking-wider mb-1.5">
                New Master Password
              </label>
              <div className="relative">
                <input
                  type={showPassword ? 'text' : 'password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="At least 12 characters"
                  disabled={isSubmitting}
                  className="w-full px-3.5 py-2.5 bg-slate-50/50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500 transition-colors pr-10"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword(!showPassword)}
                  className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600"
                >
                  {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 uppercase tracking-wider mb-1.5">
                Confirm Password
              </label>
              <input
                type="password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                placeholder="Re-enter password"
                disabled={isSubmitting}
                className="w-full px-3.5 py-2.5 bg-slate-50/50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500 transition-colors"
              />
            </div>

            {/* Password Policy Checklist */}
            <div className="bg-slate-50 rounded-xl p-3 space-y-1.5 text-xs text-slate-600 border border-slate-200/60">
              <div className="flex items-center gap-2">
                {hasMinLength ? <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500" /> : <XCircle className="w-3.5 h-3.5 text-slate-400" />}
                <span>At least 12 characters</span>
              </div>
              <div className="flex items-center gap-2">
                {hasDiversity ? <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500" /> : <XCircle className="w-3.5 h-3.5 text-slate-400" />}
                <span>Sufficient character variety</span>
              </div>
              <div className="flex items-center gap-2">
                {hasComplexity ? <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500" /> : <XCircle className="w-3.5 h-3.5 text-slate-400" />}
                <span>3 of uppercase, lowercase, numbers, symbols</span>
              </div>
              <div className="flex items-center gap-2">
                {passwordsMatch ? <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500" /> : <XCircle className="w-3.5 h-3.5 text-slate-400" />}
                <span>Passwords match</span>
              </div>
            </div>

            <Button
              type="submit"
              fullWidth
              size="md"
              loading={isSubmitting}
              disabled={!isSetupValid}
              icon={CheckCircle2}
            >
              Initialize Master Password
            </Button>
          </form>
        )}

        {/* =================================================================== */}
        {/* VIEW 3: RECOVERY REQUEST                                            */}
        {/* =================================================================== */}
        {viewMode === 'recovery_request' && (
          <form onSubmit={handleRequestRecovery} className="space-y-4">
            <div className="bg-blue-50 border border-blue-200/80 rounded-xl p-3 text-xs text-blue-800 leading-relaxed">
              Enter your Admin Username or numeric Telegram Admin ID. The bot will send a 6-digit recovery code directly to your private Telegram chat.
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 uppercase tracking-wider mb-1.5">
                Admin Username or Telegram ID
              </label>
              <input
                type="text"
                value={identifier}
                onChange={(e) => setIdentifier(e.target.value)}
                placeholder="e.g. admin or 99887766"
                disabled={isSubmitting || lockoutRemaining > 0}
                className="w-full px-3.5 py-2.5 bg-slate-50/50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500 transition-colors"
              />
            </div>

            <Button
              type="submit"
              fullWidth
              size="md"
              loading={isSubmitting}
              disabled={lockoutRemaining > 0}
              icon={Send}
            >
              Send Recovery Code to Telegram
            </Button>

            <button
              type="button"
              onClick={() => {
                setErrorMessage(null);
                setSuccessMessage(null);
                setViewMode('login');
              }}
              className="w-full text-center text-xs text-slate-600 hover:text-slate-800 font-medium py-1.5 flex items-center justify-center gap-1.5"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              Back to Login
            </button>
          </form>
        )}

        {/* =================================================================== */}
        {/* VIEW 4: RECOVERY VERIFY & RESET                                     */}
        {/* =================================================================== */}
        {viewMode === 'recovery_verify' && (
          <form onSubmit={handleResetPassword} className="space-y-4">
            <div>
              <label className="block text-xs font-semibold text-slate-700 uppercase tracking-wider mb-1.5">
                6-Digit Telegram Recovery Code
              </label>
              <input
                type="text"
                maxLength={6}
                value={recoveryCode}
                onChange={(e) => setRecoveryCode(e.target.value.replace(/\D/g, ''))}
                placeholder="123456"
                disabled={isSubmitting}
                className="w-full tracking-widest text-center text-lg font-mono font-bold px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl focus:outline-none focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500"
              />
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 uppercase tracking-wider mb-1.5">
                New Master Password
              </label>
              <div className="relative">
                <input
                  type={showPassword ? 'text' : 'password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="At least 12 characters"
                  disabled={isSubmitting}
                  className="w-full px-3.5 py-2.5 bg-slate-50/50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500 transition-colors pr-10"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword(!showPassword)}
                  className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600"
                >
                  {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 uppercase tracking-wider mb-1.5">
                Confirm New Password
              </label>
              <input
                type="password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                placeholder="Re-enter password"
                disabled={isSubmitting}
                className="w-full px-3.5 py-2.5 bg-slate-50/50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500 transition-colors"
              />
            </div>

            {/* Password Policy Checklist */}
            <div className="bg-slate-50 rounded-xl p-3 space-y-1.5 text-xs text-slate-600 border border-slate-200/60">
              <div className="flex items-center gap-2">
                {hasMinLength ? <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500" /> : <XCircle className="w-3.5 h-3.5 text-slate-400" />}
                <span>At least 12 characters</span>
              </div>
              <div className="flex items-center gap-2">
                {hasComplexity ? <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500" /> : <XCircle className="w-3.5 h-3.5 text-slate-400" />}
                <span>3 of uppercase, lowercase, numbers, symbols</span>
              </div>
              <div className="flex items-center gap-2">
                {passwordsMatch ? <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500" /> : <XCircle className="w-3.5 h-3.5 text-slate-400" />}
                <span>Passwords match</span>
              </div>
            </div>

            <Button
              type="submit"
              fullWidth
              size="md"
              loading={isSubmitting}
              disabled={recoveryCode.length !== 6 || !isSetupValid}
              icon={CheckCircle2}
            >
              Reset Password & Unlock
            </Button>

            <button
              type="button"
              onClick={() => {
                setErrorMessage(null);
                setSuccessMessage(null);
                setViewMode('login');
              }}
              className="w-full text-center text-xs text-slate-600 hover:text-slate-800 font-medium py-1.5 flex items-center justify-center gap-1.5"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              Back to Login
            </button>
          </form>
        )}
      </div>
    </div>
  );
}

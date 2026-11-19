import { useState, useEffect, useCallback } from 'react';
import {
  getSessionToken,
  setSessionToken,
  clearSessionToken,
  getCachedUser,
  setCachedUser,
  authApi,
} from '../api/client';

export function useTelegramAuth() {
  const [isAuthenticated, setIsAuthenticated] = useState(Boolean(getSessionToken()));
  const [isPasswordVerified, setIsPasswordVerified] = useState(false);
  const [adminUser, setAdminUser] = useState(getCachedUser());
  const [isLoading, setIsLoading] = useState(true);
  const [authError, setAuthError] = useState(null);
  const [isTelegramEnv, setIsTelegramEnv] = useState(false);
  const [tgWebApp, setTgWebApp] = useState(null);

  // Initialize Telegram WebApp SDK safely for styling / viewport integration
  useEffect(() => {
    try {
      const wa = window.Telegram?.WebApp;
      if (wa) {
        setTgWebApp(wa);
        setIsTelegramEnv(Boolean(wa.initData || wa.version));
        if (typeof wa.ready === 'function') wa.ready();
        if (typeof wa.expand === 'function') wa.expand();

        // Apply Telegram theme colors if provided
        if (wa.themeParams) {
          const root = document.documentElement;
          if (wa.themeParams.bg_color) {
            root.style.setProperty('--tg-theme-bg-color', wa.themeParams.bg_color);
          }
          if (wa.themeParams.text_color) {
            root.style.setProperty('--tg-theme-text-color', wa.themeParams.text_color);
          }
          if (wa.themeParams.hint_color) {
            root.style.setProperty('--tg-theme-hint-color', wa.themeParams.hint_color);
          }
          if (wa.themeParams.button_color) {
            root.style.setProperty('--tg-theme-button-color', wa.themeParams.button_color);
            root.style.setProperty('--tg-theme-link-color', wa.themeParams.button_color);
          }
          if (wa.themeParams.button_text_color) {
            root.style.setProperty('--tg-theme-button-text-color', wa.themeParams.button_text_color);
          }
          if (wa.themeParams.secondary_bg_color) {
            root.style.setProperty('--tg-theme-secondary-bg-color', wa.themeParams.secondary_bg_color);
          }
        }
      } else {
        setIsTelegramEnv(false);
      }
    } catch (err) {
      console.warn('Telegram WebApp SDK init skipped:', err);
      setIsTelegramEnv(false);
    }
  }, []);

  // Restore session automatically on mount (independent of Telegram initData)
  const restoreSession = useCallback(async () => {
    setIsLoading(true);
    setAuthError(null);
    try {
      const res = await authApi.getSession();
      if (res.ok && res.authenticated) {
        setIsAuthenticated(true);
        setIsPasswordVerified(Boolean(res.password_verified));
        if (res.user) {
          setAdminUser(res.user);
          setCachedUser(res.user);
        }
        return { success: true };
      } else {
        setIsAuthenticated(false);
        setIsPasswordVerified(false);
        return { success: false };
      }
    } catch (err) {
      setIsAuthenticated(false);
      setIsPasswordVerified(false);
      return { success: false, error: err?.message };
    } finally {
      setIsLoading(false);
    }
  }, []);

  // Primary Login using Username/ID + Password
  const login = useCallback(async (username, password) => {
    setAuthError(null);
    try {
      const res = await authApi.login(username, password);
      if (res.ok && res.authenticated) {
        setIsAuthenticated(true);
        setIsPasswordVerified(true);
        if (res.user) {
          setAdminUser(res.user);
          setCachedUser(res.user);
        }
        return res;
      }
      setAuthError(res.message || 'Login failed.');
      return res;
    } catch (err) {
      const msg = err?.message || 'Network error during login.';
      setAuthError(msg);
      return { ok: false, error: 'network_error', message: msg };
    }
  }, []);

  // First-time Password Setup
  const setup = useCallback(async (username, password, confirmPassword) => {
    setAuthError(null);
    try {
      const res = await authApi.setup(username, password, confirmPassword);
      if (res.ok && res.authenticated) {
        setIsAuthenticated(true);
        setIsPasswordVerified(true);
        if (res.user) {
          setAdminUser(res.user);
          setCachedUser(res.user);
        }
        return res;
      }
      setAuthError(res.message || 'Setup failed.');
      return res;
    } catch (err) {
      const msg = err?.message || 'Network error during setup.';
      setAuthError(msg);
      return { ok: false, error: 'network_error', message: msg };
    }
  }, []);

  // Password Recovery Methods
  const requestRecovery = useCallback(async (username) => {
    return authApi.requestRecovery(username);
  }, []);

  const verifyRecovery = useCallback(async (username, code) => {
    return authApi.verifyRecovery(username, code);
  }, []);

  const resetPassword = useCallback(async (username, recoveryTokenOrCode, newPassword, confirmPassword) => {
    return authApi.resetPasswordWithRecovery(username, recoveryTokenOrCode, newPassword, confirmPassword);
  }, []);

  // Logout
  const logout = useCallback(async () => {
    setIsLoading(true);
    try {
      await authApi.logout();
    } finally {
      clearSessionToken();
      setIsAuthenticated(false);
      setIsPasswordVerified(false);
      setAdminUser(null);
      setIsLoading(false);
    }
  }, []);

  // Check persistent session on mount
  useEffect(() => {
    restoreSession();
  }, [restoreSession]);

  return {
    isAuthenticated,
    isPasswordVerified,
    setIsPasswordVerified,
    adminUser,
    isLoading,
    authError,
    setAuthError,
    isTelegramEnv,
    tgWebApp,
    restoreSession,
    login,
    webLogin: (pwd) => login('', pwd),
    setup,
    webSetup: (pwd, conf) => setup('admin', pwd, conf),
    requestRecovery,
    verifyRecovery,
    resetPassword,
    logout,
  };
}

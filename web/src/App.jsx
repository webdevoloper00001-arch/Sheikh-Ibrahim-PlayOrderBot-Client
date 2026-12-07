import React, { useState, useEffect } from 'react';
import { useTelegramAuth } from './hooks/useTelegramAuth';
import { AppLayout } from './components/layout/AppLayout';
import { LoadingSpinner } from './components/common/LoadingSpinner';
import { AlertBanner } from './components/common/AlertBanner';
import { Button } from './components/common/Button';
import { PasswordGate } from './components/auth/PasswordGate';
import { Shield, Lock, Terminal, RefreshCw } from 'lucide-react';

// Modular Page Views
import { DashboardPage } from './pages/DashboardPage';
import { OrdersPage } from './pages/OrdersPage';
import { UsersPage } from './pages/UsersPage';
import { WithdrawalsPage } from './pages/WithdrawalsPage';
import { PaymentMethodsPage } from './pages/PaymentMethodsPage';
import { CurrencyPricingPage } from './pages/CurrencyPricingPage';
import { AdminPortfolioPage } from './pages/AdminPortfolioPage';
import { RefundsPage } from './pages/RefundsPage';
import { BroadcastPage } from './pages/BroadcastPage';
import { VideoTutorialsPage } from './pages/VideoTutorialsPage';
import { ReportsPage } from './pages/ReportsPage';
import { SettingsPage } from './pages/SettingsPage';

const VALID_MODULES = new Set([
  'dashboard',
  'orders',
  'users',
  'withdrawals',
  'payment-methods',
  'currency-pricing',
  'portfolio',
  'refunds',
  'broadcast',
  'video-tutorials',
  'reports',
  'settings',
]);

function getInitialModuleFromHash() {
  try {
    const raw = (window.location.hash || '').replace(/^#\/?/, '').split('?')[0].trim().toLowerCase();
    if (raw && VALID_MODULES.has(raw)) {
      return raw;
    }
  } catch {
    // Ignore hash parse issues in restricted environments
  }
  return 'dashboard';
}

export function App() {
  const {
    isAuthenticated,
    isPasswordVerified,
    setIsPasswordVerified,
    adminUser,
    isLoading,
    isTelegramEnv,
    login,
    setup,
    requestRecovery,
    verifyRecovery,
    resetPassword,
    logout,
  } = useTelegramAuth();

  const [activeModule, setActiveModule] = useState(getInitialModuleFromHash);
  const [isRefreshing, setIsRefreshing] = useState(false);

  // Keep URL hash in sync so page reloads on static hosts preserve active view without 404
  useEffect(() => {
    const targetHash = `#/${activeModule}`;
    if (window.location.hash !== targetHash) {
      try {
        window.history.replaceState(null, '', targetHash);
      } catch {
        // Ignore history API errors
      }
    }
  }, [activeModule]);

  useEffect(() => {
    const onHashChange = () => {
      setActiveModule(getInitialModuleFromHash());
    };
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  // Listen for backend 403 password_verification_required signals
  useEffect(() => {
    const handlePasswordRequired = () => {
      setIsPasswordVerified(false);
    };
    window.addEventListener('admin:password_required', handlePasswordRequired);
    return () => {
      window.removeEventListener('admin:password_required', handlePasswordRequired);
    };
  }, [setIsPasswordVerified]);

  const handleLogout = async () => {
    setIsPasswordVerified(false);
    await logout();
  };

  const handleRefresh = async () => {
    setIsRefreshing(true);
    try {
      await new Promise((res) => setTimeout(res, 500));
    } finally {
      setIsRefreshing(false);
    }
  };

  // 1. Loading state during session restoration
  if (isLoading) {
    return <LoadingSpinner fullScreen message="Restoring Administrator Session..." />;
  }

  // 2. Unauthenticated or unverified: render unified Admin Login & Recovery Gate
  if (!isAuthenticated || !isPasswordVerified) {
    return (
      <PasswordGate
        adminUser={adminUser}
        onLogin={login}
        onSetup={setup}
        onRequestRecovery={requestRecovery}
        onVerifyRecovery={verifyRecovery}
        onResetPassword={resetPassword}
        onUnlocked={() => setIsPasswordVerified(true)}
        onLogout={handleLogout}
      />
    );
  }

  // 4. Authenticated shell with modular routing
  const renderActiveModule = () => {
    switch (activeModule) {
      case 'dashboard':
        return <DashboardPage onNavigate={setActiveModule} />;
      case 'orders':
        return <OrdersPage />;
      case 'users':
        return <UsersPage />;
      case 'withdrawals':
        return <WithdrawalsPage />;
      case 'payment-methods':
        return <PaymentMethodsPage />;
      case 'currency-pricing':
        return <CurrencyPricingPage />;
      case 'portfolio':
        return <AdminPortfolioPage />;
      case 'refunds':
        return <RefundsPage />;
      case 'broadcast':
        return <BroadcastPage adminUser={adminUser} />;
      case 'video-tutorials':
        return <VideoTutorialsPage />;
      case 'reports':
        return <ReportsPage />;
      case 'settings':
        return <SettingsPage />;
      default:
        return <DashboardPage onNavigate={setActiveModule} />;
    }
  };

  return (
    <AppLayout
      activeModule={activeModule}
      onSelectModule={setActiveModule}
      adminUser={adminUser}
      onLogout={handleLogout}
      isTelegramEnv={isTelegramEnv}
      onRefresh={handleRefresh}
      isRefreshing={isRefreshing}
    >
      {renderActiveModule()}
    </AppLayout>
  );
}

export default App;

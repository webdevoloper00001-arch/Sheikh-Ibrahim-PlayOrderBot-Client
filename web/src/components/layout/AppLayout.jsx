import React, { useState } from 'react';
import { Sidebar } from './Sidebar';
import { Header } from './Header';
import { MobileNav } from './MobileNav';
import { ErrorBoundary } from '../common/ErrorBoundary';
import { AlertTriangle, RefreshCw } from 'lucide-react';
import { Button } from '../common/Button';

export function AppLayout({
  activeModule,
  onSelectModule,
  adminUser,
  onLogout,
  isTelegramEnv,
  onRefresh,
  isRefreshing,
  children,
}) {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  return (
    <div className="flex h-screen overflow-hidden bg-slate-50 font-sans text-slate-800 antialiased">
      {/* Desktop Sidebar */}
      <Sidebar
        activeModule={activeModule}
        onSelectModule={onSelectModule}
        adminUser={adminUser}
        onLogout={onLogout}
        className="hidden md:flex shrink-0"
      />

      {/* Mobile Navigation Drawer */}
      <MobileNav
        isOpen={mobileMenuOpen}
        onClose={() => setMobileMenuOpen(false)}
        activeModule={activeModule}
        onSelectModule={onSelectModule}
        adminUser={adminUser}
        onLogout={onLogout}
      />

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col min-w-0 overflow-hidden">
        <Header
          activeModule={activeModule}
          onOpenMobileMenu={() => setMobileMenuOpen(true)}
          adminUser={adminUser}
          isTelegramEnv={isTelegramEnv}
          onRefresh={onRefresh}
          isRefreshing={isRefreshing}
        />

        <main className="flex-1 overflow-y-auto p-4 sm:p-6 lg:p-8">
          <div className="max-w-7xl mx-auto space-y-6">
            <ErrorBoundary
              fallback={(error, reload) => (
                <div className="bg-white rounded-2xl border border-slate-200/80 p-8 text-center space-y-4 shadow-sm">
                  <div className="w-12 h-12 mx-auto rounded-2xl bg-rose-50 text-rose-600 flex items-center justify-center border border-rose-200/60">
                    <AlertTriangle className="w-6 h-6" />
                  </div>
                  <div className="max-w-md mx-auto space-y-1">
                    <h3 className="font-semibold text-slate-900">Module Failed to Render</h3>
                    <p className="text-xs text-slate-500">{error?.message || 'An unexpected rendering error occurred in this view.'}</p>
                  </div>
                  <Button variant="primary" size="sm" onClick={reload} icon={RefreshCw}>
                    Reload View
                  </Button>
                </div>
              )}
            >
              {children}
            </ErrorBoundary>
          </div>
        </main>
      </div>
    </div>
  );
}

import React from 'react';
import { Menu, Bell, ShieldCheck, Wifi, RefreshCw } from 'lucide-react';
import { MODULES } from './Sidebar';
import { Badge } from '../common/Badge';

function getRoleDisplayName(user) {
  if (!user) return 'Admin';
  if (user.role_display) return user.role_display;
  const r = String(user.role || '').toLowerCase().replace(/[\s-]/g, '_');
  if (r === 'super_admin' || r === 'superadmin' || r === 'owner') return 'Super Admin';
  if (r === 'support_agent' || r === 'support' || r === 'operator') return 'Support Agent';
  if (r === 'auditor' || r === 'compliance') return 'Auditor';
  return user.role || 'Admin';
}

export function Header({
  activeModule,
  onOpenMobileMenu,
  adminUser,
  isTelegramEnv,
  onRefresh,
  isRefreshing,
}) {
  const currentMod = MODULES.find((m) => m.id === activeModule) || MODULES[0];

  return (
    <header className="h-16 bg-white border-b border-slate-200 px-4 sm:px-6 flex items-center justify-between sticky top-0 z-20">
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={onOpenMobileMenu}
          aria-label="Open navigation menu"
          className="md:hidden p-2 rounded-lg text-slate-500 hover:text-slate-900 hover:bg-slate-100 transition-colors"
        >
          <Menu className="w-5 h-5" />
        </button>

        <div className="flex items-center gap-2.5">
          <h2 className="text-base font-bold text-slate-900 tracking-tight">
            {currentMod.name}
          </h2>
          <Badge variant="primary" size="sm" className="hidden sm:inline-flex font-medium">
            Live Console
          </Badge>
        </div>
      </div>

      <div className="flex items-center gap-2 sm:gap-3">
        {/* Environment Status Badge */}
        <Badge
          variant={isTelegramEnv ? 'success' : 'neutral'}
          size="sm"
          dot
          className="hidden sm:inline-flex"
        >
          {isTelegramEnv ? 'TMA Connected' : 'Web Dev Mode'}
        </Badge>

        {/* Manual Data Refresh Button */}
        {onRefresh && (
          <button
            type="button"
            onClick={onRefresh}
            disabled={isRefreshing}
            aria-label="Refresh data"
            title="Refresh module data"
            className="p-2 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition-colors disabled:opacity-50"
          >
            <RefreshCw className={`w-4 h-4 ${isRefreshing ? 'animate-spin text-brand-600' : ''}`} />
          </button>
        )}

        {/* Security Role Indicator */}
        <div className="hidden md:flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-slate-100 text-slate-700 text-xs font-medium">
          <ShieldCheck className="w-3.5 h-3.5 text-emerald-600" />
          <span>{getRoleDisplayName(adminUser)}</span>
        </div>
      </div>
    </header>
  );
}

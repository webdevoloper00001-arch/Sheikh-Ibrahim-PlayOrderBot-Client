import React from 'react';
import {
  LayoutDashboard,
  ShoppingCart,
  Users,
  Wallet,
  CreditCard,
  BookOpen,
  RotateCcw,
  Megaphone,
  BarChart3,
  Sliders,
  ShieldCheck,
  History,
  LogOut,
  Shield,
  Coins,
} from 'lucide-react';

export const MODULES = [
  { id: 'dashboard', name: 'Dashboard', icon: LayoutDashboard },
  { id: 'orders', name: 'Orders', icon: ShoppingCart },
  { id: 'users', name: 'Users', icon: Users },
  { id: 'withdrawals', name: 'Withdrawals', icon: Wallet },
  { id: 'payment-methods', name: 'Payment Methods', icon: CreditCard },
  { id: 'currency-pricing', name: 'Currency & Pricing', icon: Coins },
  { id: 'ledger', name: 'Financial Ledger', icon: BookOpen },
  { id: 'refunds', name: 'Refunds & Disputes', icon: RotateCcw },
  { id: 'broadcast', name: 'Broadcast', icon: Megaphone },
  { id: 'reports', name: 'Reports & Analytics', icon: BarChart3 },
  { id: 'settings', name: 'Bot Settings', icon: Sliders },
  { id: 'roles', name: 'Admin Roles & RBAC', icon: ShieldCheck },
  { id: 'audit-trail', name: 'Audit Trail', icon: History },
];

export function Sidebar({
  activeModule,
  onSelectModule,
  adminUser,
  onLogout,
  className = '',
}) {
  return (
    <aside className={`w-64 bg-white border-r border-slate-200 flex flex-col h-full ${className}`}>
      {/* Brand Header */}
      <div className="h-16 px-5 border-b border-slate-100 flex items-center gap-3">
        <div className="h-9 w-9 rounded-xl bg-gradient-to-tr from-brand-600 to-indigo-500 flex items-center justify-center text-white shadow-sm shadow-brand-500/20">
          <Shield className="w-5 h-5" />
        </div>
        <div>
          <h1 className="text-sm font-bold text-slate-900 tracking-tight leading-none">PlayOrderBot</h1>
          <p className="text-[10px] text-slate-400 mt-1 uppercase font-semibold tracking-wider">Control Center</p>
        </div>
      </div>

      {/* Navigation List */}
      <div className="flex-1 overflow-y-auto px-3 py-4 space-y-1">
        <div className="px-3 pb-2 text-[10px] font-bold uppercase tracking-wider text-slate-400">
          Modules
        </div>
        {MODULES.map((mod) => {
          const Icon = mod.icon;
          const isActive = activeModule === mod.id;
          return (
            <button
              key={mod.id}
              type="button"
              onClick={() => onSelectModule(mod.id)}
              className={`
                w-full flex items-center gap-3 px-3 py-2.5 rounded-lg text-xs font-medium transition-all
                ${isActive
                  ? 'bg-brand-50 text-brand-700 font-semibold shadow-xs'
                  : 'text-slate-600 hover:text-slate-900 hover:bg-slate-50'}
              `}
            >
              <Icon className={`w-4 h-4 shrink-0 ${isActive ? 'text-brand-600' : 'text-slate-400'}`} />
              <span className="truncate">{mod.name}</span>
            </button>
          );
        })}
      </div>

      {/* Admin User & Session Footer */}
      <div className="p-3 border-t border-slate-100 bg-slate-50/60">
        <div className="flex items-center justify-between gap-2 p-2 rounded-lg bg-white border border-slate-200/60 shadow-subtle">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-8 h-8 rounded-full bg-brand-100 text-brand-700 flex items-center justify-center text-xs font-bold shrink-0">
              {adminUser?.first_name?.charAt(0) || 'A'}
            </div>
            <div className="min-w-0">
              <p className="text-xs font-semibold text-slate-800 truncate">
                {adminUser?.first_name || 'Administrator'}
              </p>
              <p className="text-[10px] text-slate-400 truncate">
                {adminUser?.username ? `@${adminUser.username}` : `ID: ${adminUser?.id || 'Admin'}`}
              </p>
            </div>
          </div>
          {onLogout && (
            <button
              type="button"
              onClick={onLogout}
              aria-label="Logout"
              title="Logout session"
              className="p-1.5 rounded-lg text-slate-400 hover:text-rose-600 hover:bg-rose-50 transition-colors"
            >
              <LogOut className="w-4 h-4" />
            </button>
          )}
        </div>
      </div>
    </aside>
  );
}

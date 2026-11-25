import React from 'react';

/**
 * SummaryCard: A clean, scannable summary metric card used across Admin Panel pages.
 * Displays key count/amount metrics, icons with subtle colored badges, contextual subtext,
 * and optional click-to-filter action.
 */
export function SummaryCard({
  title,
  value,
  subtext,
  icon: Icon,
  badgeText,
  color = 'text-brand-600',
  bg = 'bg-brand-50',
  border = 'border-slate-200/80',
  onClick,
  active = false,
}) {
  return (
    <div
      onClick={onClick}
      role={onClick ? 'button' : undefined}
      tabIndex={onClick ? 0 : undefined}
      className={`bg-white rounded-xl border p-4 shadow-subtle flex flex-col justify-between transition-all ${border} ${
        active
          ? 'ring-2 ring-brand-500 border-brand-500 bg-brand-50/20 shadow-md'
          : onClick
          ? 'cursor-pointer hover:border-slate-300 hover:shadow-md'
          : ''
      }`}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="space-y-1">
          <p className="text-[11px] font-semibold text-slate-500 uppercase tracking-wider">{title}</p>
          <p className="text-xl sm:text-2xl font-bold text-slate-900 tracking-tight">{value}</p>
        </div>
        {Icon && (
          <div className={`p-2.5 rounded-xl ${bg} ${color} shrink-0`}>
            <Icon className="w-5 h-5" />
          </div>
        )}
      </div>
      {(subtext || badgeText) && (
        <div className="mt-3 pt-2.5 border-t border-slate-100 flex items-center justify-between text-xs text-slate-500">
          <span className="truncate">{subtext}</span>
          {badgeText && (
            <span className="ml-2 font-medium text-slate-700 bg-slate-100 px-2 py-0.5 rounded-full text-[11px] shrink-0">
              {badgeText}
            </span>
          )}
        </div>
      )}
    </div>
  );
}

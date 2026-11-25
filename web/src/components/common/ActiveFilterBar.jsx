import React from 'react';
import { X, RotateCcw } from 'lucide-react';

/**
 * ActiveFilterBar: Displays active filter badges with single-click dismiss
 * and a prominent 'Reset All' button when filters are active.
 */
export function ActiveFilterBar({ filters = [], onReset, className = '' }) {
  const activeFilters = filters.filter((f) => f && f.active);

  if (activeFilters.length === 0) return null;

  return (
    <div className={`flex flex-wrap items-center gap-2 pt-2.5 pb-1 ${className}`}>
      <span className="text-[11px] font-semibold text-slate-500 uppercase tracking-wider mr-1">
        Active Filters:
      </span>
      {activeFilters.map((f, i) => (
        <span
          key={i}
          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-slate-100 text-slate-700 border border-slate-200"
        >
          <span className="text-slate-500">{f.label}:</span>
          <span className="font-semibold text-slate-900">{f.value}</span>
          {f.onClear && (
            <button
              type="button"
              onClick={f.onClear}
              className="p-0.5 rounded-full hover:bg-slate-200 text-slate-500 hover:text-slate-800 transition-colors"
              title={`Remove ${f.label} filter`}
            >
              <X className="w-3 h-3" />
            </button>
          )}
        </span>
      ))}
      {onReset && (
        <button
          type="button"
          onClick={onReset}
          className="inline-flex items-center gap-1 text-xs font-semibold text-brand-600 hover:text-brand-700 ml-1 underline decoration-brand-200 hover:decoration-brand-500 transition-colors cursor-pointer"
        >
          <RotateCcw className="w-3 h-3" />
          Reset All
        </button>
      )}
    </div>
  );
}

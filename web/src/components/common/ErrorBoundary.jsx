import React from 'react';
import { AlertTriangle, RefreshCw, LogOut, ChevronDown } from 'lucide-react';
import { Button } from './Button';

/**
 * Top-level and module-level React ErrorBoundary component.
 * Prevents uncaught rendering errors from creating a completely blank white screen.
 */
export class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = {
      hasError: false,
      error: null,
      errorInfo: null,
      showDetails: false,
    };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error };
  }

  componentDidCatch(error, errorInfo) {
    console.error('[AdminErrorBoundary] Uncaught rendering error:', error, errorInfo);
    this.setState({ errorInfo });
    if (typeof this.props.onError === 'function') {
      this.props.onError(error, errorInfo);
    }
  }

  handleReload = () => {
    window.location.reload();
  };

  handleReset = () => {
    try {
      localStorage.removeItem('admin_session_token');
      sessionStorage.removeItem('admin_session_token');
      localStorage.removeItem('admin_csrf_token');
      sessionStorage.removeItem('admin_csrf_token');
      localStorage.removeItem('admin_user_data');
      sessionStorage.removeItem('admin_user_data');
    } catch {
      // Safe storage cleanup
    }
    window.location.href = '/admin';
  };

  render() {
    if (this.state.hasError) {
      if (typeof this.props.fallback === 'function') {
        return this.props.fallback(this.state.error, this.handleReload);
      }

      return (
        <div className="min-h-screen bg-slate-50 flex items-center justify-center p-4">
          <div className="w-full max-w-lg bg-white rounded-2xl shadow-elevated border border-slate-200/80 p-6 sm:p-8 space-y-6">
            <div className="flex items-center gap-4">
              <div className="w-12 h-12 rounded-2xl bg-rose-50 text-rose-600 flex items-center justify-center shrink-0 border border-rose-200/60">
                <AlertTriangle className="w-6 h-6" />
              </div>
              <div>
                <h2 className="text-lg font-bold text-slate-900 tracking-tight">
                  Application Rendering Error
                </h2>
                <p className="text-xs text-slate-500 mt-0.5">
                  The Admin Control Center encountered an unexpected rendering error and prevented a blank screen.
                </p>
              </div>
            </div>

            <div className="p-3.5 bg-rose-50/50 rounded-xl border border-rose-200/50 text-xs text-rose-800 space-y-1">
              <div className="font-semibold text-rose-900">Error Description:</div>
              <div className="font-mono break-all leading-relaxed">
                {this.state.error?.message || 'Unknown runtime error'}
              </div>
            </div>

            <div className="flex flex-col sm:flex-row gap-2.5">
              <Button
                variant="primary"
                onClick={this.handleReload}
                icon={RefreshCw}
                className="flex-1"
              >
                Reload Panel
              </Button>
              <Button
                variant="outline"
                onClick={this.handleReset}
                icon={LogOut}
                className="flex-1"
              >
                Reset Session & Re-login
              </Button>
            </div>

            {this.state.errorInfo && (
              <div className="pt-2 border-t border-slate-100">
                <button
                  type="button"
                  onClick={() => this.setState((prev) => ({ showDetails: !prev.showDetails }))}
                  className="flex items-center justify-between w-full text-xs text-slate-500 hover:text-slate-700 py-1 font-medium select-none"
                >
                  <span>Technical Diagnostics</span>
                  <ChevronDown
                    className={`w-3.5 h-3.5 transition-transform duration-200 ${
                      this.state.showDetails ? 'rotate-180' : ''
                    }`}
                  />
                </button>
                {this.state.showDetails && (
                  <pre className="mt-2 p-3 bg-slate-900 text-slate-200 rounded-lg text-[11px] font-mono overflow-x-auto max-h-48 leading-relaxed">
                    {this.state.errorInfo.componentStack}
                  </pre>
                )}
              </div>
            )}
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}

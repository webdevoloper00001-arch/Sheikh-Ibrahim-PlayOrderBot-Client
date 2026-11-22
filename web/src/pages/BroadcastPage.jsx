import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Megaphone,
  Send,
  Users,
  ShieldAlert,
  RefreshCw,
  Clock,
  CheckCircle2,
  AlertTriangle,
  XCircle,
  Eye,
  Info,
  Radio,
  Calendar,
  FileText,
  Search,
  Filter,
  Check,
  Ban,
  TrendingUp,
} from 'lucide-react';
import { Card, CardHeader, CardBody } from '../components/common/Card';
import { Table, TableHead, TableBody, TableRow, TableCell } from '../components/common/Table';
import { Button } from '../components/common/Button';
import { Badge } from '../components/common/Badge';
import { Modal } from '../components/common/Modal';
import { AlertBanner } from '../components/common/AlertBanner';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { broadcastApi } from '../api/broadcast';
import { getCachedUser } from '../api/client';

const TARGET_OPTIONS = [
  { id: 'all', label: 'All Active Users', desc: 'All registered users excluding suspended/blocked accounts.' },
  { id: 'active', label: 'Active Status Only', desc: 'Users explicitly in ACTIVE standing.' },
  { id: 'buyers', label: 'Verified Buyers', desc: 'Users who have successfully completed at least one order.' },
  { id: 'with_balance', label: 'Users with Balance', desc: 'Users currently holding available BDT reward balance.' },
  { id: 'admins', label: 'Admins Only (Test)', desc: 'Authorized system administrators only.' },
];

const STATUS_FILTERS = [
  { id: 'ALL', label: 'All' },
  { id: 'COMPLETED', label: 'Completed' },
  { id: 'SCHEDULED', label: 'Scheduled' },
  { id: 'QUEUED', label: 'Queued' },
  { id: 'DRAFT', label: 'Drafts' },
  { id: 'CANCELLED', label: 'Cancelled' },
  { id: 'PARTIAL_FAILURE', label: 'Partial Failure' },
  { id: 'FAILED', label: 'Failed' },
];

export function BroadcastPage({ adminUser: propAdminUser }) {
  const [target, setTarget] = useState('all');
  const [message, setMessage] = useState('');
  const [parseMode, setParseMode] = useState('HTML');
  const [isScheduled, setIsScheduled] = useState(false);
  const [scheduledDate, setScheduledDate] = useState('');

  // Audience estimation
  const [audience, setAudience] = useState(null);
  const [isLoadingAudience, setIsLoadingAudience] = useState(false);

  // Campaign history
  const [campaigns, setCampaigns] = useState([]);
  const [totalCampaigns, setTotalCampaigns] = useState(0);
  const [isLoadingCampaigns, setIsLoadingCampaigns] = useState(false);
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [searchQuery, setSearchQuery] = useState('');

  // Metrics summary
  const [metrics, setMetrics] = useState({
    total_broadcasts: 0,
    draft: 0,
    scheduled: 0,
    queued: 0,
    completed: 0,
    cancelled: 0,
    failed: 0,
    partial_failure: 0,
    live_enabled: false,
    total_sent: 0,
    total_failed: 0,
    delivery_rate_percent: 100.0,
  });

  // Action states
  const [isSendingTest, setIsSendingTest] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [confirmModalOpen, setConfirmModalOpen] = useState(false);
  const [cancelModalCampaign, setCancelModalCampaign] = useState(null);
  const [dispatchExistingCampaign, setDispatchExistingCampaign] = useState(null);
  const [errorModalCampaign, setErrorModalCampaign] = useState(null);
  const [isCancelling, setIsCancelling] = useState(false);
  const [error, setError] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);
  const [serverCanDispatch, setServerCanDispatch] = useState(false);

  // RBAC
  const isSuperAdmin = useMemo(() => {
    if (serverCanDispatch === true) return true;
    const user = propAdminUser || getCachedUser();
    if (!user) return false;
    if (user.is_super_admin === true) return true;
    const r = String(user.role || '').toLowerCase().replace(/[\s-]/g, '_');
    const rd = String(user.role_display || '').toLowerCase().replace(/[\s-]/g, '_');
    return ['super_admin', 'superadmin', 'owner'].includes(r) || ['super_admin', 'superadmin', 'owner'].includes(rd);
  }, [propAdminUser, serverCanDispatch]);

  const fetchAudience = useCallback(async () => {
    setIsLoadingAudience(true);
    try {
      const res = await broadcastApi.getAudience(target);
      if (res && res.audience) {
        setAudience(res.audience);
      }
    } catch (err) {
      console.error('Failed to load audience estimation:', err);
    } finally {
      setIsLoadingAudience(false);
    }
  }, [target]);

  const fetchCampaigns = useCallback(async () => {
    setIsLoadingCampaigns(true);
    try {
      const res = await broadcastApi.listCampaigns({
        status: statusFilter,
        search: searchQuery.trim(),
        limit: 50,
      });
      if (res && res.ok !== false) {
        setCampaigns(Array.isArray(res.campaigns) ? res.campaigns : []);
        setTotalCampaigns(typeof res.total === 'number' ? res.total : (res.campaigns || []).length);
        if (res.metrics) {
          setMetrics(res.metrics);
        }
        if (res.can_dispatch !== undefined) {
          setServerCanDispatch(Boolean(res.can_dispatch));
        }
      }
    } catch (err) {
      console.error('Failed to load campaigns:', err);
    } finally {
      setIsLoadingCampaigns(false);
    }
  }, [statusFilter, searchQuery]);

  useEffect(() => {
    fetchAudience();
  }, [fetchAudience]);

  useEffect(() => {
    fetchCampaigns();
  }, [fetchCampaigns]);

  const handleSendTest = async () => {
    if (!message.trim()) return;
    setIsSendingTest(true);
    setError(null);
    try {
      await broadcastApi.sendTest({ message: message.trim(), parse_mode: parseMode });
      setSuccessMsg('Test message sent to your Telegram account (dry-run safe).');
    } catch (err) {
      setError(err.message || 'Failed to send test announcement.');
    } finally {
      setIsSendingTest(false);
    }
  };

  const handleSaveDraft = async () => {
    if (!message.trim()) {
      setError('Please provide message content to save a draft.');
      return;
    }
    setIsSubmitting(true);
    setError(null);
    try {
      await broadcastApi.createCampaign({
        target_audience: target,
        message: message.trim(),
        parse_mode: parseMode,
        is_draft: true,
      });
      setSuccessMsg('Campaign draft saved successfully.');
      setMessage('');
      setIsScheduled(false);
      setScheduledDate('');
      await fetchCampaigns();
    } catch (err) {
      setError(err.message || 'Failed to save campaign draft.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleCreateAndDispatch = async () => {
    if (!message.trim()) return;
    setIsSubmitting(true);
    setError(null);
    try {
      const payload = {
        target_audience: target,
        message: message.trim(),
        parse_mode: parseMode,
        is_draft: false,
      };

      if (isScheduled && scheduledDate) {
        payload.scheduled_at = scheduledDate;
      }

      // 1. Create campaign
      const createRes = await broadcastApi.createCampaign(payload);
      const campaignId = createRes?.campaign?.id;
      if (!campaignId) throw new Error('Failed to create campaign record.');

      // 2. Dispatch immediately if not scheduled
      if (!isScheduled) {
        await broadcastApi.dispatchCampaign(campaignId);
        setSuccessMsg(`Broadcast campaign ${campaignId} successfully dispatched!`);
      } else {
        setSuccessMsg(`Broadcast campaign ${campaignId} successfully scheduled for ${scheduledDate}.`);
      }

      setConfirmModalOpen(false);
      setMessage('');
      setIsScheduled(false);
      setScheduledDate('');
      await fetchCampaigns();
      await fetchAudience();
    } catch (err) {
      setError(err.message || 'Failed to dispatch broadcast campaign.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleCancelCampaign = async () => {
    if (!cancelModalCampaign) return;
    setIsCancelling(true);
    setError(null);
    try {
      await broadcastApi.cancelCampaign(cancelModalCampaign.id);
      setSuccessMsg(`Broadcast campaign ${cancelModalCampaign.id} cancelled.`);
      setCancelModalCampaign(null);
      await fetchCampaigns();
    } catch (err) {
      setError(err.message || 'Failed to cancel broadcast campaign.');
    } finally {
      setIsCancelling(false);
    }
  };

  const handleDispatchExisting = async (campaignId) => {
    setIsSubmitting(true);
    setError(null);
    try {
      await broadcastApi.dispatchCampaign(campaignId);
      setSuccessMsg(`Campaign ${campaignId} dispatched successfully.`);
      await fetchCampaigns();
    } catch (err) {
      setError(err.message || 'Failed to dispatch campaign.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const getStatusBadgeVariant = (st) => {
    const s = String(st || '').toUpperCase();
    if (s === 'COMPLETED') return 'success';
    if (s === 'SENDING') return 'primary';
    if (s === 'SCHEDULED') return 'indigo';
    if (s === 'QUEUED') return 'warning';
    if (s === 'DRAFT') return 'neutral';
    if (s === 'CANCELLED') return 'neutral';
    if (s === 'PARTIAL_FAILURE') return 'warning';
    if (s === 'FAILED') return 'danger';
    return 'neutral';
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            <Megaphone className="w-5 h-5 text-indigo-600" />
            Telegram Broadcast System
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            Publish announcements, maintenance notices, and promotions via rate-limited bot broadcasts (&le;30 msg/s).
          </p>
        </div>
        <Button
          size="sm"
          variant="outline"
          onClick={() => { fetchAudience(); fetchCampaigns(); }}
          disabled={isLoadingCampaigns}
        >
          <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${isLoadingCampaigns ? 'animate-spin' : ''}`} />
          Refresh
        </Button>
      </div>

      {/* Notifications */}
      {error && (
        <AlertBanner
          variant="error"
          title="Broadcast Error"
          message={error}
          onDismiss={() => setError(null)}
        />
      )}
      {successMsg && (
        <AlertBanner
          variant="success"
          title="Operation Succeeded"
          message={successMsg}
          onDismiss={() => setSuccessMsg(null)}
        />
      )}

      {/* Non-Super Admin View-Only Notice */}
      {!isSuperAdmin && (
        <div className="bg-amber-50 border border-amber-200 rounded-lg p-3.5 flex items-start gap-3">
          <ShieldAlert className="w-4 h-4 text-amber-600 mt-0.5 flex-shrink-0" />
          <div className="text-xs text-amber-800">
            <span className="font-semibold">Restricted Access: </span>
            You have view-only access to broadcast campaign history. Only Super Administrators can compose, schedule, and dispatch announcements.
          </div>
        </div>
      )}

      {/* Metric Cards (Section 4) */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        <div className="bg-white p-3.5 rounded-xl border border-slate-200 shadow-2xs">
          <span className="text-[11px] font-medium text-slate-500 block">Total Campaigns</span>
          <span className="text-xl font-bold text-slate-900 mt-1 block">{metrics.total_broadcasts}</span>
          <span className="text-[10px] text-slate-400 mt-0.5 block">Recorded history</span>
        </div>
        <div className="bg-white p-3.5 rounded-xl border border-slate-200 shadow-2xs">
          <span className="text-[11px] font-medium text-indigo-600 block">Scheduled / Queued</span>
          <span className="text-xl font-bold text-indigo-700 mt-1 block">{(metrics.scheduled || 0) + (metrics.queued || 0)}</span>
          <span className="text-[10px] text-indigo-500 mt-0.5 block">{metrics.scheduled} sched, {metrics.queued} queued</span>
        </div>
        <div className="bg-white p-3.5 rounded-xl border border-slate-200 shadow-2xs">
          <span className="text-[11px] font-medium text-emerald-600 block">Completed</span>
          <span className="text-xl font-bold text-emerald-700 mt-1 block">{metrics.completed}</span>
          <span className="text-[10px] text-emerald-500 mt-0.5 block">{metrics.total_sent.toLocaleString()} sent</span>
        </div>
        <div className="bg-white p-3.5 rounded-xl border border-slate-200 shadow-2xs">
          <span className="text-[11px] font-medium text-slate-500 block">Drafts</span>
          <span className="text-xl font-bold text-slate-700 mt-1 block">{metrics.draft}</span>
          <span className="text-[10px] text-slate-400 mt-0.5 block">Unsent drafts</span>
        </div>
        <div className="bg-white p-3.5 rounded-xl border border-slate-200 shadow-2xs">
          <span className="text-[11px] font-medium text-slate-500 block">Cancelled</span>
          <span className="text-xl font-bold text-slate-600 mt-1 block">{metrics.cancelled}</span>
          <span className="text-[10px] text-slate-400 mt-0.5 block">Aborted before send</span>
        </div>
        <div className="bg-white p-3.5 rounded-xl border border-slate-200 shadow-2xs">
          <span className="text-[11px] font-medium text-brand-600 block">Delivery Rate</span>
          <span className="text-xl font-bold text-brand-700 mt-1 block">{metrics.delivery_rate_percent}%</span>
          <span className="text-[10px] text-slate-400 mt-0.5 block">{metrics.total_failed} failed</span>
        </div>
      </div>

      {/* Grid: Composer & Safety Card */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="lg:col-span-2 space-y-4">
          <Card>
            <CardHeader
              title="Compose Announcement"
              subtitle="Supports Telegram HTML tags (<b>, <i>, <code>, <a href='...'>) and Markdown"
            />
            <CardBody className="space-y-4">
              {/* Target Audience */}
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1.5 flex items-center justify-between">
                  <span>Target Audience</span>
                  <span className="text-[11px] font-normal text-slate-400">
                    {isLoadingAudience ? (
                      'Calculating...'
                    ) : audience ? (
                      `Eligible: ${audience.total_eligible.toLocaleString()} users (${audience.excluded_suspended} suspended/blocked excluded)`
                    ) : (
                      'Audience ready'
                    )}
                  </span>
                </label>
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2">
                  {TARGET_OPTIONS.map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      onClick={() => setTarget(t.id)}
                      disabled={!isSuperAdmin}
                      className={`p-2.5 rounded-lg text-left border transition-all text-xs ${
                        target === t.id
                          ? 'bg-indigo-50/50 border-indigo-600 text-indigo-900 font-semibold ring-1 ring-indigo-600'
                          : 'bg-white border-slate-200 text-slate-600 hover:bg-slate-50'
                      }`}
                    >
                      <div className="font-medium text-slate-900">{t.label}</div>
                      <div className="text-[10px] text-slate-400 truncate mt-0.5">{t.desc}</div>
                    </button>
                  ))}
                </div>
              </div>

              {/* Message Content */}
              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <label className="block text-xs font-semibold text-slate-700">
                    Message Content
                  </label>
                  <div className="flex items-center gap-3">
                    <span className="text-[11px] text-slate-400 font-mono">
                      {message.length} / 4096
                    </span>
                    <div className="flex items-center gap-1.5">
                      <span className="text-[11px] text-slate-400">Parse Mode:</span>
                      <select
                        value={parseMode}
                        onChange={(e) => setParseMode(e.target.value)}
                        disabled={!isSuperAdmin}
                        className="text-xs border border-slate-200 rounded px-2 py-0.5 bg-white text-slate-700 font-medium"
                      >
                        <option value="HTML">HTML</option>
                        <option value="MarkdownV2">MarkdownV2</option>
                        <option value="PLAIN">Plain Text</option>
                      </select>
                    </div>
                  </div>
                </div>
                <textarea
                  rows={6}
                  value={message}
                  onChange={(e) => setMessage(e.target.value)}
                  placeholder="<b>🔔 Important Maintenance Notice</b>&#10;&#10;PlayOrderBot will undergo scheduled maintenance..."
                  disabled={!isSuperAdmin}
                  className="w-full rounded-lg border border-slate-300 p-3 text-sm font-mono focus:border-brand-500 focus:ring-2 focus:ring-brand-100 focus:outline-none disabled:bg-slate-50"
                />
              </div>

              {/* Schedule For Later Option */}
              <div className="p-3 bg-slate-50 border border-slate-200 rounded-lg flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs">
                <div className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    id="schedule-toggle"
                    checked={isScheduled}
                    onChange={(e) => setIsScheduled(e.target.checked)}
                    disabled={!isSuperAdmin}
                    className="rounded border-slate-300 text-brand-600 focus:ring-brand-500"
                  />
                  <label htmlFor="schedule-toggle" className="font-semibold text-slate-800 cursor-pointer flex items-center gap-1.5">
                    <Clock className="w-3.5 h-3.5 text-indigo-600" />
                    Schedule for later delivery
                  </label>
                </div>
                {isScheduled && (
                  <div className="flex items-center gap-2">
                    <span className="text-slate-500 font-medium">Delivery Time (UTC):</span>
                    <input
                      type="datetime-local"
                      value={scheduledDate}
                      onChange={(e) => setScheduledDate(e.target.value)}
                      disabled={!isSuperAdmin}
                      className="border border-slate-300 rounded px-2 py-1 text-xs bg-white text-slate-800"
                    />
                  </div>
                )}
              </div>

              {/* Message Live Preview */}
              {message.trim() && (
                <div className="bg-slate-900 text-white rounded-lg p-3.5 text-xs font-sans space-y-1 shadow-sm">
                  <div className="text-[10px] text-slate-400 font-mono uppercase tracking-wider mb-1 flex items-center gap-1">
                    <Eye className="w-3 h-3 text-indigo-400" />
                    Telegram Live Preview
                  </div>
                  <div
                    className="whitespace-pre-wrap leading-relaxed text-slate-100"
                    dangerouslySetInnerHTML={{
                      __html: parseMode === 'HTML'
                        ? message.replace(/<script\b[^<]*(?:(?!<\/script>)<[^<]*)*<\/script>/gi, '')
                        : message,
                    }}
                  />
                </div>
              )}

              {/* Action Buttons */}
              {isSuperAdmin && (
                <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100">
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={handleSaveDraft}
                    disabled={!message.trim() || isSubmitting}
                  >
                    Save as Draft
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={handleSendTest}
                    disabled={!message.trim() || isSendingTest}
                  >
                    {isSendingTest ? 'Sending...' : 'Send Test to Self'}
                  </Button>
                  <Button
                    size="sm"
                    variant="primary"
                    onClick={() => setConfirmModalOpen(true)}
                    disabled={!message.trim() || isSubmitting}
                  >
                    {isScheduled ? 'Schedule Broadcast' : 'Dispatch Broadcast'}
                  </Button>
                </div>
              )}
            </CardBody>
          </Card>
        </div>

        {/* Safety & Compliance Card */}
        <div className="space-y-4">
          <Card>
            <CardHeader title="Safety Protocols" subtitle="Rate-limits & Telegram compliance" />
            <CardBody className="text-xs text-slate-600 space-y-3">
              <div className="p-3 bg-amber-50 rounded-lg border border-amber-200 text-amber-900">
                <p className="font-semibold mb-1 flex items-center gap-1.5">
                  <AlertTriangle className="w-4 h-4 text-amber-600" />
                  Telegram Flood Control
                </p>
                <p className="text-[11px] leading-relaxed">
                  Broadcasts are strictly throttled to a maximum of <strong>30 messages/second</strong> to prevent bot account suspensions.
                </p>
              </div>

              <div className="p-3 bg-emerald-50 rounded-lg border border-emerald-200 text-emerald-900">
                <p className="font-semibold mb-1 flex items-center gap-1.5">
                  <CheckCircle2 className="w-4 h-4 text-emerald-600" />
                  Automatic Compliance Filtering
                </p>
                <p className="text-[11px] leading-relaxed">
                  Users in <code>SUSPENDED</code> or <code>BLOCKED</code> status are strictly excluded from all target audience lists.
                </p>
              </div>

              {metrics.live_enabled ? (
                <div className="p-3 bg-rose-50 rounded-lg border border-rose-200 text-rose-900">
                  <p className="font-semibold mb-1 flex items-center gap-1.5">
                    <Radio className="w-4 h-4 text-rose-600 animate-pulse" />
                    Live Telegram Broadcast Active
                  </p>
                  <p className="text-[11px] leading-relaxed">
                    <code>BROADCAST_LIVE_ENABLED=true</code> is currently active. Dispatched announcements are delivered directly to real user Telegram accounts.
                  </p>
                </div>
              ) : (
                <div className="p-3 bg-slate-50 rounded-lg border border-slate-200 text-slate-700">
                  <p className="font-semibold mb-1 flex items-center gap-1.5">
                    <ShieldAlert className="w-4 h-4 text-slate-500" />
                    Dry-Run Mode Guarantee
                  </p>
                  <p className="text-[11px] leading-relaxed">
                    <code>BROADCAST_LIVE_ENABLED=false</code> guarantees dry-run simulations. Zero unsolicited production Telegram messages are dispatched.
                  </p>
                </div>
              )}

              <div className="text-[11px] text-slate-400 pt-2 border-t border-slate-100">
                All broadcast dispatch operations are permanently recorded with institutional timestamps in the audit trail.
              </div>
            </CardBody>
          </Card>
        </div>
      </div>

      {/* Campaign History Table */}
      <Card>
        <div className="p-4 border-b border-slate-100 flex flex-col sm:flex-row gap-3 items-center justify-between">
          <div className="flex gap-1 bg-slate-100 p-1 rounded-lg w-full sm:w-auto overflow-x-auto">
            {STATUS_FILTERS.map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setStatusFilter(tab.id)}
                className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors whitespace-nowrap ${
                  statusFilter === tab.id
                    ? 'bg-white text-slate-900 shadow-2xs'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>

          <div className="w-full sm:w-64 relative">
            <input
              type="text"
              placeholder="Search campaigns..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full pl-8 pr-3 py-1.5 text-xs border border-slate-200 rounded-lg focus:outline-none focus:border-brand-500"
            />
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2.5" />
          </div>
        </div>

        {isLoadingCampaigns ? (
          <div className="flex items-center justify-center p-12">
            <LoadingSpinner size="lg" text="Loading campaigns..." />
          </div>
        ) : campaigns.length === 0 ? (
          <div className="p-12 text-center text-slate-500">
            <Megaphone className="w-10 h-10 text-slate-300 mx-auto mb-3" />
            <p className="text-sm font-medium text-slate-700">No Broadcast Campaigns</p>
            <p className="text-xs text-slate-500 mt-1">
              Zero announcement campaigns match the selected filters.
            </p>
          </div>
        ) : (
          <Table>
            <TableHead>
              <tr>
                <TableCell isHeader>Campaign ID</TableCell>
                <TableCell isHeader>Audience</TableCell>
                <TableCell isHeader>Message Preview</TableCell>
                <TableCell isHeader>Status</TableCell>
                <TableCell isHeader>Delivery (Sent / Total)</TableCell>
                <TableCell isHeader>Schedule / Created (UTC)</TableCell>
                <TableCell isHeader className="text-right">Actions</TableCell>
              </tr>
            </TableHead>
            <TableBody>
              {campaigns.map((c) => {
                const canCancel = ['QUEUED', 'SCHEDULED', 'DRAFT'].includes(String(c.status || '').toUpperCase());
                const canDispatch = ['QUEUED', 'SCHEDULED', 'DRAFT', 'FAILED', 'PARTIAL_FAILURE'].includes(String(c.status || '').toUpperCase());
                const isRetry = ['FAILED', 'PARTIAL_FAILURE'].includes(String(c.status || '').toUpperCase());
                return (
                  <TableRow key={c.id} className="hover:bg-slate-50/50">
                    <TableCell className="font-mono text-xs font-semibold text-slate-900">
                      {c.id}
                    </TableCell>
                    <TableCell className="text-xs capitalize font-medium text-slate-700">
                      {String(c.target_audience || 'All').replace(/_/g, ' ')}
                    </TableCell>
                    <TableCell className="text-xs text-slate-600 max-w-xs truncate font-mono">
                      {c.message}
                    </TableCell>
                    <TableCell>
                      <Badge variant={getStatusBadgeVariant(c.status)} dot>
                        {c.status || 'QUEUED'}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-xs text-slate-700 font-mono">
                      <strong>{c.sent_count || 0}</strong> / {c.total_targets || 0}
                      {c.failed_count > 0 && (
                        <button
                          type="button"
                          onClick={() => setErrorModalCampaign(c)}
                          className="text-rose-600 ml-1.5 hover:underline font-semibold"
                          title="Click to view failure details"
                        >
                          ({c.failed_count} failed)
                        </button>
                      )}
                    </TableCell>
                    <TableCell className="text-xs text-slate-500 whitespace-nowrap">
                      {c.scheduled_at ? (
                        <span className="text-indigo-600 font-medium flex items-center gap-1">
                          <Clock className="w-3 h-3" />
                          {c.scheduled_at.slice(0, 16)}
                        </span>
                      ) : (
                        c.created_at ? c.created_at.slice(0, 16) : 'N/A'
                      )}
                    </TableCell>
                    <TableCell className="text-right whitespace-nowrap">
                      {isSuperAdmin && (
                        <div className="flex items-center justify-end gap-1.5">
                          {canDispatch && (
                            <Button
                              size="xs"
                              variant={isRetry ? "outline" : "ghost"}
                              onClick={() => setDispatchExistingCampaign(c)}
                              disabled={isSubmitting}
                            >
                              {isRetry ? "Retry" : "Dispatch"}
                            </Button>
                          )}
                          {canCancel && (
                            <Button
                              size="xs"
                              variant="ghost"
                              className="text-rose-600 hover:text-rose-700"
                              onClick={() => setCancelModalCampaign(c)}
                              disabled={isSubmitting}
                            >
                              Cancel
                            </Button>
                          )}
                        </div>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </Card>

      {/* Confirmation Modal: Dispatch */}
      <Modal
        isOpen={confirmModalOpen}
        onClose={() => setConfirmModalOpen(false)}
        title={isScheduled ? "Confirm Scheduled Broadcast" : "Confirm Mass Broadcast Dispatch"}
        maxWidth="max-w-md"
      >
        <div className="space-y-4">
          {metrics.live_enabled ? (
            <div className="p-3 bg-rose-50 rounded-lg border border-rose-200 text-xs text-rose-900 flex items-start gap-2.5">
              <AlertTriangle className="w-4 h-4 text-rose-600 mt-0.5 flex-shrink-0" />
              <div>
                <strong>🚨 LIVE TELEGRAM BROADCAST:</strong> You are about to {isScheduled ? 'schedule' : 'dispatch'} this announcement to approximately{' '}
                <strong>{audience ? audience.total_eligible.toLocaleString() : 'all eligible'} users</strong>.
                Real Telegram messages will be delivered directly to users' Telegram accounts!
              </div>
            </div>
          ) : (
            <div className="p-3 bg-amber-50 rounded-lg border border-amber-200 text-xs text-amber-900 flex items-start gap-2.5">
              <AlertTriangle className="w-4 h-4 text-amber-600 mt-0.5 flex-shrink-0" />
              <div>
                You are about to {isScheduled ? 'schedule' : 'dispatch'} this announcement to approximately{' '}
                <strong>{audience ? audience.total_eligible.toLocaleString() : 'all eligible'} users</strong>.
                This operation executes within institutional dry-run mode (live delivery safely disabled).
              </div>
            </div>
          )}

          <div className="bg-slate-50 p-3 rounded border border-slate-200 text-xs text-slate-700 space-y-1">
            <div><strong>Target:</strong> {target.toUpperCase()}</div>
            <div><strong>Parse Mode:</strong> {parseMode}</div>
            {isScheduled && <div><strong>Scheduled For:</strong> {scheduledDate} UTC</div>}
            <div className="truncate"><strong>Preview:</strong> {message.slice(0, 80)}...</div>
          </div>

          <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100">
            <Button
              type="button"
              variant="ghost"
              onClick={() => setConfirmModalOpen(false)}
              disabled={isSubmitting}
            >
              Cancel
            </Button>
            <Button
              variant="primary"
              onClick={handleCreateAndDispatch}
              isLoading={isSubmitting}
            >
              {isScheduled ? 'Confirm & Schedule' : 'Confirm & Dispatch'}
            </Button>
          </div>
        </div>
      </Modal>

      {/* Confirmation Modal: Cancel Campaign */}
      {cancelModalCampaign && (
        <Modal
          isOpen={true}
          onClose={() => setCancelModalCampaign(null)}
          title="Confirm Campaign Cancellation"
          maxWidth="max-w-md"
        >
          <div className="space-y-4">
            <p className="text-xs text-slate-600">
              Are you sure you want to cancel campaign{' '}
              <strong className="font-mono text-slate-900">{cancelModalCampaign.id}</strong>?
              This will transition the campaign status to <code>CANCELLED</code> and prevent execution.
            </p>
            <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100">
              <Button
                type="button"
                variant="ghost"
                onClick={() => setCancelModalCampaign(null)}
                disabled={isCancelling}
              >
                Go Back
              </Button>
              <Button
                variant="danger"
                onClick={handleCancelCampaign}
                isLoading={isCancelling}
              >
                Confirm Cancellation
              </Button>
            </div>
          </div>
        </Modal>
      )}

      {/* Confirmation Modal: Dispatch Existing / Retry */}
      {dispatchExistingCampaign && (
        <Modal
          isOpen={true}
          onClose={() => setDispatchExistingCampaign(null)}
          title={
            ['FAILED', 'PARTIAL_FAILURE'].includes(String(dispatchExistingCampaign.status || '').toUpperCase())
              ? "Confirm Campaign Retry"
              : "Confirm Campaign Dispatch"
          }
          maxWidth="max-w-md"
        >
          <div className="space-y-4">
            {metrics.live_enabled ? (
              <div className="p-3 bg-rose-50 rounded-lg border border-rose-200 text-xs text-rose-900 flex items-start gap-2.5">
                <AlertTriangle className="w-4 h-4 text-rose-600 mt-0.5 flex-shrink-0" />
                <div>
                  <strong>🚨 LIVE TELEGRAM BROADCAST:</strong> You are about to dispatch campaign{' '}
                  <strong className="font-mono">{dispatchExistingCampaign.id}</strong>.
                  Real Telegram messages will be delivered directly to users' Telegram accounts!
                </div>
              </div>
            ) : (
              <div className="p-3 bg-amber-50 rounded-lg border border-amber-200 text-xs text-amber-900 flex items-start gap-2.5">
                <AlertTriangle className="w-4 h-4 text-amber-600 mt-0.5 flex-shrink-0" />
                <div>
                  You are about to dispatch campaign <strong className="font-mono">{dispatchExistingCampaign.id}</strong>.
                  This operation executes within institutional dry-run mode (live delivery safely disabled).
                </div>
              </div>
            )}

            <div className="bg-slate-50 p-3 rounded border border-slate-200 text-xs text-slate-700 space-y-1">
              <div><strong>Campaign ID:</strong> <span className="font-mono">{dispatchExistingCampaign.id}</span></div>
              <div><strong>Target Audience:</strong> {String(dispatchExistingCampaign.target_audience || 'ALL').toUpperCase()}</div>
              <div><strong>Current Status:</strong> {dispatchExistingCampaign.status}</div>
              <div><strong>Delivered / Total:</strong> {dispatchExistingCampaign.sent_count || 0} / {dispatchExistingCampaign.total_targets || 0}</div>
              <div className="truncate"><strong>Preview:</strong> {dispatchExistingCampaign.message?.slice(0, 80)}...</div>
            </div>

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100">
              <Button
                type="button"
                variant="ghost"
                onClick={() => setDispatchExistingCampaign(null)}
                disabled={isSubmitting}
              >
                Cancel
              </Button>
              <Button
                variant={['FAILED', 'PARTIAL_FAILURE'].includes(String(dispatchExistingCampaign.status || '').toUpperCase()) ? "warning" : "primary"}
                onClick={async () => {
                  const cid = dispatchExistingCampaign.id;
                  setDispatchExistingCampaign(null);
                  await handleDispatchExisting(cid);
                }}
                isLoading={isSubmitting}
              >
                {['FAILED', 'PARTIAL_FAILURE'].includes(String(dispatchExistingCampaign.status || '').toUpperCase())
                  ? "Confirm & Retry"
                  : "Confirm & Dispatch"}
              </Button>
            </div>
          </div>
        </Modal>
      )}

      {/* Error Details Modal */}
      {errorModalCampaign && (
        <Modal
          isOpen={true}
          onClose={() => setErrorModalCampaign(null)}
          title={`Delivery Errors — Campaign ${errorModalCampaign.id}`}
          maxWidth="max-w-md"
        >
          <div className="space-y-3">
            <p className="text-xs text-slate-600">
              Recorded failure details ({errorModalCampaign.failed_count || 0} failed out of {errorModalCampaign.total_targets || 0}):
            </p>
            {errorModalCampaign.errors && errorModalCampaign.errors.length > 0 ? (
              <div className="max-h-60 overflow-y-auto space-y-1.5 border border-slate-200 rounded p-2 bg-slate-50 font-mono text-[11px]">
                {errorModalCampaign.errors.map((err, idx) => (
                  <div key={idx} className="flex items-center justify-between py-1 border-b border-slate-200/60 last:border-b-0">
                    <span className="text-slate-800">User ID: {err.user_id}</span>
                    <Badge variant="danger">{err.error}</Badge>
                  </div>
                ))}
              </div>
            ) : (
              <div className="text-xs text-slate-500 italic">No detailed error logs recorded for this campaign.</div>
            )}
            <div className="flex justify-end pt-2 border-t border-slate-100">
              <Button size="sm" variant="ghost" onClick={() => setErrorModalCampaign(null)}>
                Close
              </Button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}

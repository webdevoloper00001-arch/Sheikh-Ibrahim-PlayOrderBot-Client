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
  { id: 'buyers', label: 'Verified Buyers', desc: 'Users who have successfully completed at least one order.' },
  { id: 'with_balance', label: 'Users with Balance', desc: 'Users currently holding available BDT reward balance.' },
  { id: 'admins', label: 'Admins Only (Test)', desc: 'Authorized system administrators only.' },
];

export function BroadcastPage() {
  const [target, setTarget] = useState('all');
  const [message, setMessage] = useState('');
  const [parseMode, setParseMode] = useState('HTML');

  // Audience estimation
  const [audience, setAudience] = useState(null);
  const [isLoadingAudience, setIsLoadingAudience] = useState(false);

  // Campaign history
  const [campaigns, setCampaigns] = useState([]);
  const [isLoadingCampaigns, setIsLoadingCampaigns] = useState(false);

  // States
  const [isSendingTest, setIsSendingTest] = useState(false);
  const [isDispatching, setIsDispatching] = useState(false);
  const [confirmModalOpen, setConfirmModalOpen] = useState(false);
  const [error, setError] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);

  // RBAC
  const currentUser = useMemo(() => getCachedUser(), []);
  const isSuperAdmin = useMemo(() => {
    return (currentUser?.role || '').toLowerCase() === 'super_admin';
  }, [currentUser]);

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
      const res = await broadcastApi.listCampaigns();
      if (res && res.campaigns) {
        setCampaigns(res.campaigns);
      }
    } catch (err) {
      console.error('Failed to load campaigns:', err);
    } finally {
      setIsLoadingCampaigns(false);
    }
  }, []);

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
      setSuccessMsg('Test message sent to your Telegram account.');
    } catch (err) {
      setError(err.message || 'Failed to send test announcement.');
    } finally {
      setIsSendingTest(false);
    }
  };

  const handleCreateAndDispatch = async () => {
    if (!message.trim()) return;
    setIsDispatching(true);
    setError(null);
    try {
      // 1. Create campaign
      const createRes = await broadcastApi.createCampaign({
        target_audience: target,
        message: message.trim(),
        parse_mode: parseMode,
      });

      const campaignId = createRes?.campaign?.id;
      if (!campaignId) throw new Error('Failed to create campaign record.');

      // 2. Dispatch campaign
      await broadcastApi.dispatchCampaign(campaignId);

      setSuccessMsg(`Broadcast campaign ${campaignId} successfully dispatched!`);
      setConfirmModalOpen(false);
      setMessage('');
      await fetchCampaigns();
      await fetchAudience();
    } catch (err) {
      setError(err.message || 'Failed to dispatch broadcast campaign.');
    } finally {
      setIsDispatching(false);
    }
  };

  const getStatusBadgeVariant = (st) => {
    const s = String(st || '').toUpperCase();
    if (s === 'COMPLETED') return 'success';
    if (s === 'SENDING') return 'primary';
    if (s === 'QUEUED') return 'warning';
    if (s === 'CANCELLED') return 'neutral';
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
          variant="ghost"
          icon={RefreshCw}
          onClick={() => { fetchAudience(); fetchCampaigns(); }}
          disabled={isLoadingCampaigns}
        >
          Refresh
        </Button>
      </div>

      {/* Notifications */}
      {error && (
        <AlertBanner
          variant="error"
          title="Broadcast Error"
          message={error}
          onClose={() => setError(null)}
        />
      )}
      {successMsg && (
        <AlertBanner
          variant="success"
          title="Success"
          message={successMsg}
          onClose={() => setSuccessMsg(null)}
        />
      )}

      {/* Non-Super Admin View-Only Notice */}
      {!isSuperAdmin && (
        <div className="bg-amber-50 border border-amber-200 rounded-lg p-3.5 flex items-start gap-3">
          <ShieldAlert className="w-4 h-4 text-amber-600 mt-0.5 flex-shrink-0" />
          <div className="text-xs text-amber-800">
            <span className="font-semibold">Restricted Access: </span>
            You have view-only access to broadcast campaign history. Only Super Administrators can compose and dispatch announcements.
          </div>
        </div>
      )}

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
                      `Eligible: ${audience.total_eligible.toLocaleString()} users (${audience.excluded_suspended} suspended excluded)`
                    ) : (
                      'Audience ready'
                    )}
                  </span>
                </label>
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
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
                  <div className="flex items-center gap-2">
                    <span className="text-[11px] text-slate-400">Parse Mode:</span>
                    <select
                      value={parseMode}
                      onChange={(e) => setParseMode(e.target.value)}
                      disabled={!isSuperAdmin}
                      className="text-xs border border-slate-200 rounded px-2 py-0.5 bg-white text-slate-700"
                    >
                      <option value="HTML">HTML</option>
                      <option value="MarkdownV2">MarkdownV2</option>
                    </select>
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

              {/* Message Preview */}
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
                    variant="outline"
                    size="sm"
                    onClick={handleSendTest}
                    disabled={!message.trim() || isSendingTest}
                  >
                    {isSendingTest ? 'Sending...' : 'Send Test to Self'}
                  </Button>
                  <Button
                    size="sm"
                    icon={Send}
                    onClick={() => setConfirmModalOpen(true)}
                    disabled={!message.trim() || isDispatching}
                  >
                    Dispatch Broadcast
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

              <div className="text-[11px] text-slate-400 pt-2 border-t border-slate-100">
                All broadcast dispatch operations are permanently recorded with institutional timestamps in the audit trail.
              </div>
            </CardBody>
          </Card>
        </div>
      </div>

      {/* Campaign History Table */}
      <Card>
        <CardHeader
          title="Broadcast Campaign History"
          subtitle="Recent announcements, queue status, and delivery metrics"
        />
        {isLoadingCampaigns ? (
          <div className="flex items-center justify-center p-12">
            <LoadingSpinner size="lg" />
          </div>
        ) : campaigns.length === 0 ? (
          <div className="p-12 text-center text-slate-500">
            <Megaphone className="w-10 h-10 text-slate-300 mx-auto mb-3" />
            <p className="text-sm font-medium text-slate-700">No Broadcast Campaigns</p>
            <p className="text-xs text-slate-500 mt-1">
              Zero announcement campaigns have been dispatched yet.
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
                <TableCell isHeader>Created (BST)</TableCell>
              </tr>
            </TableHead>
            <TableBody>
              {campaigns.map((c) => (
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
                  </TableCell>
                  <TableCell className="text-xs text-slate-500 whitespace-nowrap">
                    {c.created_at ? c.created_at.slice(0, 16) : 'N/A'}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Card>

      {/* Confirmation Modal */}
      <Modal
        isOpen={confirmModalOpen}
        onClose={() => setConfirmModalOpen(false)}
        title="Confirm Mass Broadcast Dispatch"
        maxWidth="max-w-md"
      >
        <div className="space-y-4">
          <div className="p-3 bg-amber-50 rounded-lg border border-amber-200 text-xs text-amber-900 flex items-start gap-2.5">
            <AlertTriangle className="w-4 h-4 text-amber-600 mt-0.5 flex-shrink-0" />
            <div>
              You are about to dispatch this announcement to approximately{' '}
              <strong>{audience ? audience.total_eligible.toLocaleString() : 'all eligible'} users</strong>.
              This action cannot be undone and will be executed at &le;30 msgs/second.
            </div>
          </div>

          <div className="bg-slate-50 p-3 rounded border border-slate-200 text-xs text-slate-700 space-y-1">
            <div><strong>Target:</strong> {target.toUpperCase()}</div>
            <div><strong>Parse Mode:</strong> {parseMode}</div>
            <div className="truncate"><strong>Preview:</strong> {message.slice(0, 80)}...</div>
          </div>

          <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100">
            <Button
              type="button"
              variant="ghost"
              onClick={() => setConfirmModalOpen(false)}
              disabled={isDispatching}
            >
              Cancel
            </Button>
            <Button
              variant="primary"
              onClick={handleCreateAndDispatch}
              disabled={isDispatching}
            >
              {isDispatching ? 'Dispatching...' : 'Confirm & Dispatch'}
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}

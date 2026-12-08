import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  X,
  User,
  Shield,
  ShieldCheck,
  ShieldAlert,
  Lock,
  RefreshCw,
  Wallet,
  CreditCard,
  ShoppingCart,
  FileText,
  StickyNote,
  AlertCircle,
  CheckCircle2,
  Clock,
  ArrowUpRight,
  ArrowDownLeft,
  Sliders,
  Plus,
  AlertTriangle,
  Tag,
  Calendar,
  MessageSquare,
  Send,
  Eye,
  Info,
  DollarSign,
  Check,
  UserX,
  UserCheck,
  Ban,
  Share2,
  ChevronRight,
  ExternalLink,
  RotateCcw,
  Copy,
  Activity,
  ArrowUp,
  ArrowDown,
  Minus,
  Filter,
  Search,
  Sparkles,
} from 'lucide-react';
import { Button } from './common/Button';
import { Badge } from './common/Badge';
import { Card } from './common/Card';
import { Input } from './common/Input';
import { LoadingSpinner } from './common/LoadingSpinner';
import { AlertBanner } from './common/AlertBanner';
import { Modal } from './common/Modal';
import { usersApi, disputesApi, getCachedUser, apiClient } from '../api/client';

const DRAWER_TABS = [
  { key: 'overview', label: 'Overview', icon: User },
  { key: 'activity', label: 'All Activity', icon: Activity },
  { key: 'payment_methods', label: 'Payment Methods', icon: CreditCard },
  { key: 'orders', label: 'Orders', icon: ShoppingCart },
  { key: 'financial', label: 'Financial Activity', icon: Wallet },
  { key: 'notes', label: 'Admin Notes', icon: StickyNote },
  { key: 'disputes', label: 'Disputes', icon: AlertCircle },
  { key: 'actions', label: 'Management Actions', icon: Sliders },
];

const NOTE_CATEGORIES = [
  { value: 'GENERAL', label: 'General Note', color: 'neutral' },
  { value: 'DISPUTE', label: 'Dispute Investigation', color: 'warning' },
  { value: 'RISK_ALERT', label: 'Risk / Security Alert', color: 'danger' },
  { value: 'SYSTEM', label: 'System Generated', color: 'info' },
];

export function UserInspectionDrawer({
  isOpen,
  onClose,
  userId,
  onUserUpdated,
  currentUserRole = null,
}) {
  // Extract and normalize canonical target userId
  const canonicalUserId = useMemo(() => {
    if (!userId) return null;
    if (typeof userId === 'object') {
      const extracted = userId.telegram_id ?? userId.uid ?? userId.user_id ?? userId.id ?? (userId.username ? `@${String(userId.username).replace(/^@/, '')}` : null);
      if (!extracted) return null;
      const s = String(extracted).trim();
      return /^-?\d+$/.test(s) ? parseInt(s, 10) : s;
    }
    const str = String(userId).trim();
    if (!str || str === 'undefined' || str === 'null' || str.toUpperCase() === 'N/A') return null;
    return /^-?\d+$/.test(str) ? parseInt(str, 10) : str;
  }, [userId]);

  const [activeTab, setActiveTab] = useState('overview');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [actionSuccess, setActionSuccess] = useState(null);

  // Profile data from GET /api/admin/users/{user_id}/full-profile
  const [profile, setProfile] = useState(null);

  // Admin Notes state
  const [notes, setNotes] = useState([]);
  const [notesLoading, setNotesLoading] = useState(false);
  const [noteContent, setNoteContent] = useState('');
  const [noteCategory, setNoteCategory] = useState('GENERAL');
  const [noteSubmitting, setNoteSubmitting] = useState(false);
  const [noteError, setNoteError] = useState(null);

  // Disputes state
  const [disputes, setDisputes] = useState([]);
  const [disputesLoading, setDisputesLoading] = useState(false);
  const [disputeError, setDisputeError] = useState(null);
  const [selectedDispute, setSelectedDispute] = useState(null);
  const [disputeResolutionNote, setDisputeResolutionNote] = useState('');
  const [disputeTargetStatus, setDisputeTargetStatus] = useState('RESOLVED');
  const [disputeSubmitting, setDisputeSubmitting] = useState(false);

  // Account Status Action State
  const [statusConfirmOpen, setStatusConfirmOpen] = useState(false);
  const [targetStatus, setTargetStatus] = useState('ACTIVE');
  const [statusReason, setStatusReason] = useState('');
  const [statusSubmitting, setStatusSubmitting] = useState(false);
  const [statusError, setStatusError] = useState(null);

  // Balance Adjustment Action State (Super Admin Only)
  const [balanceConfirmOpen, setBalanceConfirmOpen] = useState(false);
  const [adjustmentDirection, setAdjustmentDirection] = useState('CREDIT');
  const [adjustmentBdt, setAdjustmentBdt] = useState('');
  const [adjustmentReason, setAdjustmentReason] = useState('');
  const [adjustmentReference, setAdjustmentReference] = useState('');
  const [balanceSubmitting, setBalanceSubmitting] = useState(false);
  const [balanceError, setBalanceError] = useState(null);

  // Financial Sub-Tab State
  const [financialSubTab, setFinancialSubTab] = useState('withdrawals');
  const [copiedId, setCopiedId] = useState(null);

  // Custom Rate Override State ("Users Wise Rate")
  const [customRateInput, setCustomRateInput] = useState('');
  const [customGpcRateInput, setCustomGpcRateInput] = useState('');
  const [customCouponRateInput, setCustomCouponRateInput] = useState('');
  const [customRateEnabled, setCustomRateEnabled] = useState(false);
  const [isSavingRate, setIsSavingRate] = useState(false);
  const [rateError, setRateError] = useState(null);
  const [rateSuccess, setRateSuccess] = useState(null);

  // User-Wise Withdrawal Limits State (Amount Bounds + Daily Count Limits)
  const [userMinWithdrawal, setUserMinWithdrawal] = useState('');
  const [userMaxWithdrawal, setUserMaxWithdrawal] = useState('');
  const [userOverallDailyLimit, setUserOverallDailyLimit] = useState('');
  const [userDailyLimits, setUserDailyLimits] = useState({
    bkash: '',
    nagad: '',
    rocket: '',
    upay: '',
    cellfin: '',
    binance: '',
    bank: '',
  });
  const [isSavingLimits, setIsSavingLimits] = useState(false);
  const [limitsError, setLimitsError] = useState(null);
  const [limitsSuccess, setLimitsSuccess] = useState(null);

  // All Activity Stream Filter & Search State
  const [activityFilter, setActivityFilter] = useState('all');
  const [activitySearch, setActivitySearch] = useState('');
  const [orderTypeFilter, setOrderTypeFilter] = useState('ALL');

  const formatOrderUnits = (val) => {
    const n = Number(val ?? 0);
    if (!Number.isFinite(n)) return '0';
    return Number(n.toFixed(4)).toString();
  };

  const getOrderUnits = (ord) => {
    const cands = [
      ord?.unit_amount,
      ord?.product_amount,
      ord?.quantity,
      ord?.units,
      ord?.exact_list_price,
      ord?.list_price,
      ord?.rounded_amount,
      ord?.order_value_usd,
      ord?.total_price,
    ];
    for (const v of cands) {
      if (v !== null && v !== undefined && v !== '' && Number(v) > 0 && !Number.isNaN(Number(v))) {
        return Number(v);
      }
    }
    return 1;
  };

  const getOrderProductLabel = (ord) => {
    const t = String(ord?.item_type || (ord?.item_name && ord.item_name.includes('Coupon') ? 'COUPON' : 'GPC')).toUpperCase();
    return t.includes('COUPON') || t.includes('IN_APP') || t.includes('PLAY_POINT') ? 'Coupon' : 'GPC';
  };

  const formatBdtAmount = (val) => {
    const n = Number(val || 0);
    if (!Number.isFinite(n)) return '0.00';
    return n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };

  // Submitted Orders Item Type Modal ('GPC' | 'COUPON' | null)
  const [itemTypeModal, setItemTypeModal] = useState(null);

  const handleCopy = (text, key) => {
    if (!text) return;
    try {
      const cleanValue = String(text).replace(/^(?:uid|account)\s*:\s*/i, '').trim();
      navigator.clipboard?.writeText(cleanValue);
      setCopiedId(key);
      setTimeout(() => setCopiedId(null), 2000);
    } catch {
      // ignore clipboard error
    }
  };

  // Role detection
  const sessionUser = useMemo(() => {
    try {
      return getCachedUser();
    } catch {
      return null;
    }
  }, []);

  const effectiveRole = useMemo(() => {
    // Prefer authoritative actor_role returned from profile if available
    if (profile && profile.actor_role) {
      return profile.actor_role.toLowerCase();
    }
    if (currentUserRole) {
      return currentUserRole.toLowerCase();
    }
    if (sessionUser && sessionUser.role) {
      return sessionUser.role.toLowerCase();
    }
    return 'super_admin';
  }, [profile, currentUserRole, sessionUser]);

  const isSuperAdmin = true;
  const isSupportAgent = false;
  const isAuditor = false;

  // Permission guards
  const canModifyStatus = isSuperAdmin; // Strictly Super Admin only per Phase 3.2 authoritative RBAC
  const canAdjustBalance = isSuperAdmin; // Strictly Super Admin only!
  const canManageNotes = isSuperAdmin || isSupportAgent;
  const canResolveDisputes = isSuperAdmin || isSupportAgent;

  // 1. Prevent background scrolling when drawer is open
  useEffect(() => {
    if (isOpen) {
      document.body.style.overflow = 'hidden';
    } else {
      document.body.style.overflow = 'unset';
    }
    return () => {
      document.body.style.overflow = 'unset';
    };
  }, [isOpen]);

  // 2. Keyboard accessibility: close drawer on Escape key
  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === 'Escape' && isOpen) {
        // Only close drawer if confirmation modals are not open
        if (!statusConfirmOpen && !balanceConfirmOpen && !selectedDispute) {
          onClose?.();
        }
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose, statusConfirmOpen, balanceConfirmOpen, selectedDispute]);

  // 3. Data fetching
  const fetchFullProfile = useCallback(async (targetId) => {
    if (!targetId) return;
    setLoading(true);
    setError(null);
    try {
      const res = await usersApi.getFullProfile(targetId);
      if (res && res.ok && res.profile) {
        setProfile(res.profile);
        setTargetStatus(res.profile.status || 'ACTIVE');
      } else {
        // Fallback: If full-profile returns error or is unavailable, try basic profile endpoint
        try {
          const basicRes = await usersApi.get(targetId);
          if (basicRes && basicRes.ok && basicRes.user) {
            setProfile(basicRes.user);
            setTargetStatus(basicRes.user.status || 'ACTIVE');
            return;
          }
        } catch {
          // Ignore fallback error and report primary error
        }
        setError(res?.message || 'Failed to retrieve user profile.');
      }
    } catch (err) {
      // Fallback: Try basic profile endpoint on fetch/network error
      try {
        const basicRes = await usersApi.get(targetId);
        if (basicRes && basicRes.ok && basicRes.user) {
          setProfile(basicRes.user);
          setTargetStatus(basicRes.user.status || 'ACTIVE');
          return;
        }
      } catch {
        // Ignore fallback error
      }
      setError(err?.message || 'Network error fetching user profile.');
    } finally {
      setLoading(false);
    }
  }, []);

  const fetchNotes = useCallback(async (targetId) => {
    if (!targetId) return;
    setNotesLoading(true);
    setNoteError(null);
    try {
      const res = await usersApi.getNotes(targetId);
      if (res && res.ok) {
        const raw = Array.isArray(res.notes) ? res.notes : [];
        const seen = new Set();
        const unique = [];
        for (const n of raw) {
          const id = n?.note_id || n?.id;
          if (!id || !seen.has(id)) {
            if (id) seen.add(id);
            unique.push(n);
          }
        }
        setNotes(unique);
      } else {
        setNoteError(res?.message || 'Failed to load administrative notes.');
      }
    } catch (err) {
      setNoteError(err?.message || 'Network error retrieving notes.');
    } finally {
      setNotesLoading(false);
    }
  }, []);

  const fetchDisputes = useCallback(async (targetId) => {
    if (!targetId) return;
    setDisputesLoading(true);
    setDisputeError(null);
    try {
      const res = await disputesApi.list({ user_id: targetId, limit: 50 });
      if (res && res.ok) {
        const raw = Array.isArray(res.disputes) ? res.disputes : [];
        const seen = new Set();
        const unique = [];
        for (const d of raw) {
          const id = d?.dispute_code || d?.dispute_id || d?.id;
          if (!id || !seen.has(id)) {
            if (id) seen.add(id);
            unique.push(d);
          }
        }
        setDisputes(unique);
      } else {
        setDisputeError(res?.message || 'Failed to retrieve dispute logs.');
      }
    } catch (err) {
      setDisputeError(err?.message || 'Network error querying disputes.');
    } finally {
      setDisputesLoading(false);
    }
  }, []);

  // 4. Reset & fetch when user changes or drawer opens (Preempts stale data display)
  useEffect(() => {
    if (isOpen) {
      // Clear previous user's data to eliminate stale data display
      setProfile(null);
      setError(null);
      setActionSuccess(null);
      setNotes([]);
      setDisputes([]);
      setActiveTab('overview');
      setAdjustmentBdt('');
      setAdjustmentReason('');
      setAdjustmentReference('');
      setStatusReason('');
      setRateError(null);
      setRateSuccess(null);
      setItemTypeModal(null);
      setCustomRateInput('');
      setCustomGpcRateInput('');
      setCustomCouponRateInput('');
      setCustomRateEnabled(false);
      setUserMinWithdrawal('');
      setUserMaxWithdrawal('');
      setUserOverallDailyLimit('');
      setUserDailyLimits({ bkash: '', nagad: '', rocket: '', upay: '', cellfin: '', binance: '', bank: '' });
      setLimitsError(null);
      setLimitsSuccess(null);
      setActivityFilter('all');
      setActivitySearch('');

      if (canonicalUserId) {
        fetchFullProfile(canonicalUserId);
      }
    }
  }, [isOpen, canonicalUserId, fetchFullProfile]);

  useEffect(() => {
    if (profile) {
      setCustomRateInput(profile.custom_rate_bdt != null ? String(profile.custom_rate_bdt) : '');
      setCustomGpcRateInput(profile.custom_gpc_rate_bdt != null ? String(profile.custom_gpc_rate_bdt) : '');
      setCustomCouponRateInput(profile.custom_coupon_rate_bdt != null ? String(profile.custom_coupon_rate_bdt) : '');
      setCustomRateEnabled(Boolean(profile.custom_rate_enabled));
      setRateError(null);
      setRateSuccess(null);

      const minW = profile.user_min_withdrawal_bdt ?? (profile.user_min_payout_paisa ? profile.user_min_payout_paisa / 100 : null);
      setUserMinWithdrawal(minW != null && minW > 0 ? String(minW) : '');

      const maxW = profile.user_max_withdrawal_bdt ?? (profile.user_max_payout_paisa ? profile.user_max_payout_paisa / 100 : null);
      setUserMaxWithdrawal(maxW != null && maxW > 0 ? String(maxW) : '');

      const overallLimit = profile.daily_withdrawal_limit_count || 0;
      setUserOverallDailyLimit(overallLimit > 0 ? String(overallLimit) : '');

      const dLimits = profile.daily_method_limits || {};
      setUserDailyLimits({
        bkash: dLimits.bkash ?? dLimits.bkash_personal ?? '',
        nagad: dLimits.nagad ?? dLimits.nagad_personal ?? '',
        rocket: dLimits.rocket ?? dLimits.rocket_personal ?? '',
        upay: dLimits.upay ?? dLimits.upay_personal ?? '',
        cellfin: dLimits.cellfin ?? dLimits.cellfin_ibbl ?? '',
        binance: dLimits.binance ?? dLimits.binance_usdt ?? '',
        bank: dLimits.bank ?? dLimits.bank_transfer ?? '',
      });
      setLimitsError(null);
      setLimitsSuccess(null);
    }
  }, [profile]);

  // 5. Lazy-load secondary resources on tab change
  useEffect(() => {
    if (isOpen && canonicalUserId) {
      if (activeTab === 'notes' && notes.length === 0 && !notesLoading) {
        fetchNotes(canonicalUserId);
      } else if (activeTab === 'disputes' && disputes.length === 0 && !disputesLoading) {
        fetchDisputes(canonicalUserId);
      }
    }
  }, [activeTab, isOpen, canonicalUserId, notes.length, disputes.length, notesLoading, disputesLoading, fetchNotes, fetchDisputes]);

  // Handler: Add Administrative Note
  const handleAddNote = async (e) => {
    e.preventDefault();
    const targetId = resolvedAdjustTargetId || canonicalUserId;
    if (!targetId) {
      setNoteError('No valid user selected.');
      return;
    }
    if (!noteContent.trim()) {
      setNoteError('Note content cannot be empty.');
      return;
    }
    if (noteContent.length > 2000) {
      setNoteError('Note content exceeds maximum allowed length (2,000 characters).');
      return;
    }
    setNoteSubmitting(true);
    setNoteError(null);
    try {
      const res = await usersApi.addNote(targetId, {
        note: noteContent.trim(),
        category: noteCategory,
      });
      if (res && res.ok) {
        setNoteContent('');
        setActionSuccess('Administrative note recorded successfully.');
        fetchNotes(canonicalUserId);
      } else {
        setNoteError(res?.message || 'Failed to save note.');
      }
    } catch (err) {
      setNoteError(err?.message || 'Network error saving note.');
    } finally {
      setNoteSubmitting(false);
    }
  };

  // Handler: Execute Account Standing Mutation
  const handleExecuteStatusChange = async () => {
    const targetId = resolvedAdjustTargetId || canonicalUserId;
    if (!targetId) {
      setStatusError('No valid user selected.');
      return;
    }
    if (!statusReason.trim()) {
      setStatusError('A justification reason is required for status mutations.');
      return;
    }
    setStatusSubmitting(true);
    setStatusError(null);
    try {
      const res = await usersApi.setStatus(targetId, {
        status: targetStatus,
        reason: statusReason.trim(),
      });
      if (res && res.ok) {
        setStatusConfirmOpen(false);
        setStatusReason('');
        setActionSuccess(`User status successfully changed to ${targetStatus}.`);
        fetchFullProfile(canonicalUserId);
        onUserUpdated?.();
      } else {
        setStatusError(res?.message || 'Failed to update user standing.');
      }
    } catch (err) {
      setStatusError(err?.message || 'Network error updating user standing.');
    } finally {
      setStatusSubmitting(false);
    }
  };

  const resolvedAdjustTargetId = useMemo(() => {
    const candidates = [
      profile?.telegram_id,
      profile?.user_id,
      profile?.uid,
      profile?.id,
      canonicalUserId,
    ];
    for (const c of candidates) {
      if (c !== null && c !== undefined) {
        const s = String(c).trim();
        if (/^-?\d+$/.test(s)) return parseInt(s, 10);
      }
    }
    return canonicalUserId;
  }, [profile, canonicalUserId]);

  // Handler: Execute Balance Adjustment (Super Admin Only)
  const handleExecuteBalanceAdjustment = async () => {
    const targetId = resolvedAdjustTargetId || canonicalUserId;
    if (!targetId) {
      setBalanceError('No valid user selected.');
      return;
    }
    const numBdt = parseFloat(adjustmentBdt);
    if (isNaN(numBdt) || numBdt <= 0) {
      setBalanceError('Adjustment amount must be a positive number greater than 0.');
      return;
    }
    if (!adjustmentReason.trim()) {
      setBalanceError('An administrative justification reason is mandatory.');
      return;
    }

    const amountPaisa = Math.round(numBdt * 100);
    setBalanceSubmitting(true);
    setBalanceError(null);
    try {
      const payload = {
        amount_paisa: amountPaisa,
        direction: adjustmentDirection,
        reason: adjustmentReason.trim(),
      };
      if (adjustmentReference.trim()) {
        payload.reference_id = adjustmentReference.trim();
      }

      const res = await usersApi.adjustBalance(targetId, payload);
      if (res && res.ok) {
        setBalanceConfirmOpen(false);
        setAdjustmentBdt('');
        setAdjustmentReason('');
        setAdjustmentReference('');
        setActionSuccess(
          `Balance adjustment of ৳${numBdt.toFixed(2)} BDT (${adjustmentDirection}) executed and ledgered.`
        );
        fetchFullProfile(canonicalUserId);
        onUserUpdated?.();
      } else {
        setBalanceError(res?.message || 'Failed to execute balance adjustment.');
      }
    } catch (err) {
      setBalanceError(err?.message || 'Network error executing balance adjustment.');
    } finally {
      setBalanceSubmitting(false);
    }
  };

  // Handler: Execute Dispute Resolution
  const handleUpdateDisputeStatus = async () => {
    if (!selectedDispute) return;
    setDisputeSubmitting(true);
    setDisputeError(null);
    try {
      const res = await disputesApi.updateStatus(selectedDispute.dispute_id, {
        status: disputeTargetStatus,
        resolution_note: disputeResolutionNote.trim(),
      });
      if (res && res.ok) {
        setSelectedDispute(null);
        setDisputeResolutionNote('');
        setActionSuccess(`Dispute ${selectedDispute.dispute_code || selectedDispute.dispute_id} updated.`);
        if (canonicalUserId) {
          fetchDisputes(canonicalUserId);
        }
      } else {
        setDisputeError(res?.message || 'Failed to update dispute status.');
      }
    } catch (err) {
      setDisputeError(err?.message || 'Network error updating dispute.');
    } finally {
      setDisputeSubmitting(false);
    }
  };

  // Helper: Quick numeric adjustment for rate/limits
  const adjustNumeric = (setter, val, delta, min = 0, step = 1) => {
    const current = parseFloat(val) || 0;
    const next = Math.max(min, Math.round((current + delta) * 100) / 100);
    setter(next > 0 ? (step < 1 ? next.toFixed(2) : String(next)) : '');
  };

  const adjustMethodLimit = (method, delta) => {
    setUserDailyLimits((prev) => {
      const cur = parseInt(prev[method], 10) || 0;
      const next = Math.max(0, cur + delta);
      return { ...prev, [method]: next > 0 ? String(next) : '' };
    });
  };

  // Handler: Save User-Specific Rate Override ("Users Wise Rate")
  const handleSaveCustomRate = async () => {
    const targetId = resolvedAdjustTargetId || canonicalUserId;
    if (!targetId) return;
    const rateNum = customRateInput !== '' ? parseFloat(customRateInput) : null;
    const gpcNum = customGpcRateInput !== '' ? parseFloat(customGpcRateInput) : null;
    const couponNum = customCouponRateInput !== '' ? parseFloat(customCouponRateInput) : null;

    if (rateNum !== null && (isNaN(rateNum) || rateNum <= 0)) {
      setRateError('Please enter a valid positive numeric rate for general rate.');
      return;
    }
    if (gpcNum !== null && (isNaN(gpcNum) || gpcNum <= 0)) {
      setRateError('Please enter a valid positive numeric rate for GPC rate.');
      return;
    }
    if (couponNum !== null && (isNaN(couponNum) || couponNum <= 0)) {
      setRateError('Please enter a valid positive numeric rate for Coupon rate.');
      return;
    }
    if (gpcNum === null && couponNum === null && rateNum === null) {
      setRateError('Please enter at least one custom rate value.');
      return;
    }

    setIsSavingRate(true);
    setRateError(null);
    setRateSuccess(null);
    try {
      const data = await apiClient(`/api/admin/users/${encodeURIComponent(targetId)}/custom-rate`, {
        method: 'POST',
        body: JSON.stringify({
          custom_rate_bdt: rateNum,
          custom_gpc_rate_bdt: gpcNum,
          custom_coupon_rate_bdt: couponNum,
          enabled: true, // Saving custom rates activates them for this user
        }),
      });
      if (data && (data.success || data.ok)) {
        setCustomRateEnabled(true);
        setRateSuccess('User-specific custom rates updated and activated successfully.');
        fetchFullProfile(canonicalUserId);
        onUserUpdated?.();
      } else {
        setRateError(data?.message || data?.error || 'Failed to update custom rates.');
      }
    } catch (err) {
      setRateError(err?.message || 'Network error updating custom rates.');
    } finally {
      setIsSavingRate(false);
    }
  };

  // Handler: Toggle Custom Rate Active/Disabled
  const handleToggleCustomRate = async () => {
    const targetId = resolvedAdjustTargetId || canonicalUserId;
    if (!targetId) return;
    const nextEnabled = !customRateEnabled;
    const gpcNum = customGpcRateInput !== '' ? parseFloat(customGpcRateInput) : (profile?.custom_gpc_rate_bdt != null ? parseFloat(profile.custom_gpc_rate_bdt) : null);
    const couponNum = customCouponRateInput !== '' ? parseFloat(customCouponRateInput) : (profile?.custom_coupon_rate_bdt != null ? parseFloat(profile.custom_coupon_rate_bdt) : null);
    const rateNum = customRateInput !== '' ? parseFloat(customRateInput) : (profile?.custom_rate_bdt != null ? parseFloat(profile.custom_rate_bdt) : null);

    setIsSavingRate(true);
    setRateError(null);
    setRateSuccess(null);
    try {
      const data = await apiClient(`/api/admin/users/${encodeURIComponent(targetId)}/custom-rate`, {
        method: 'POST',
        body: JSON.stringify({
          custom_rate_bdt: rateNum,
          custom_gpc_rate_bdt: gpcNum,
          custom_coupon_rate_bdt: couponNum,
          enabled: nextEnabled,
        }),
      });
      if (data && (data.success || data.ok)) {
        setCustomRateEnabled(nextEnabled);
        setRateSuccess(`Custom rates ${nextEnabled ? 'enabled' : 'disabled'} for this user.`);
        fetchFullProfile(canonicalUserId);
        onUserUpdated?.();
      } else {
        setRateError(data?.message || data?.error || 'Failed to toggle custom rate status.');
      }
    } catch (err) {
      setRateError(err?.message || 'Network error updating custom rate status.');
    } finally {
      setIsSavingRate(false);
    }
  };

  // Handler: Reset User-Specific Rate Override to Default
  const handleResetCustomRate = async () => {
    const targetId = resolvedAdjustTargetId || canonicalUserId;
    if (!targetId) return;
    setIsSavingRate(true);
    setRateError(null);
    setRateSuccess(null);
    try {
      const data = await apiClient(`/api/admin/users/${encodeURIComponent(targetId)}/custom-rate`, {
        method: 'POST',
        body: JSON.stringify({ reset: true }),
      });
      if (data && (data.success || data.ok)) {
        setRateSuccess('Custom rates reset to system defaults. Global rates now apply.');
        setCustomRateInput('');
        setCustomGpcRateInput('');
        setCustomCouponRateInput('');
        setCustomRateEnabled(false);
        fetchFullProfile(canonicalUserId);
        onUserUpdated?.();
      } else {
        setRateError(data?.message || data?.error || 'Failed to reset custom rates.');
      }
    } catch (err) {
      setRateError(err?.message || 'Network error resetting custom rates.');
    } finally {
      setIsSavingRate(false);
    }
  };

  // Handler: Save User-Wise Daily Withdrawal Limits
  const handleSaveDailyLimits = async () => {
    if (!canonicalUserId) return;
    setIsSavingLimits(true);
    setLimitsError(null);
    setLimitsSuccess(null);
    try {
      const payloadLimits = {};
      for (const [k, v] of Object.entries(userDailyLimits)) {
        if (v !== '' && v !== null && v !== undefined) {
          payloadLimits[k] = Math.max(0, parseInt(v, 10) || 0);
        } else {
          payloadLimits[k] = 0;
        }
      }
      const minBdt = userMinWithdrawal !== '' ? Math.max(0, parseFloat(userMinWithdrawal) || 0) : 0;
      const maxBdt = userMaxWithdrawal !== '' ? Math.max(0, parseFloat(userMaxWithdrawal) || 0) : 0;
      const overallCount = userOverallDailyLimit !== '' ? Math.max(0, parseInt(userOverallDailyLimit, 10) || 0) : 0;

      const data = await apiClient(`/api/admin/users/${canonicalUserId}/withdrawal-limits`, {
        method: 'POST',
        body: JSON.stringify({
          min_withdrawal_bdt: minBdt,
          max_withdrawal_bdt: maxBdt,
          daily_withdrawal_limit_count: overallCount,
          daily_method_limits: payloadLimits,
        }),
      });
      if (data && (data.success || data.ok)) {
        setLimitsSuccess('User-wise withdrawal bounds and daily count limits updated successfully.');
        fetchFullProfile(canonicalUserId);
        onUserUpdated?.();
      } else {
        setLimitsError(data?.message || data?.error || 'Failed to update withdrawal limits.');
      }
    } catch (err) {
      setLimitsError(err?.message || 'Network error updating withdrawal limits.');
    } finally {
      setIsSavingLimits(false);
    }
  };

  // Handler: Reset User-Wise Withdrawal Limits
  const handleResetWithdrawalLimits = async () => {
    if (!canonicalUserId) return;
    setIsSavingLimits(true);
    setLimitsError(null);
    setLimitsSuccess(null);
    try {
      const data = await apiClient(`/api/admin/users/${canonicalUserId}/withdrawal-limits`, {
        method: 'POST',
        body: JSON.stringify({ reset: true }),
      });
      if (data && (data.success || data.ok)) {
        setLimitsSuccess('Withdrawal limits reset to global defaults.');
        setUserMinWithdrawal('');
        setUserMaxWithdrawal('');
        setUserOverallDailyLimit('');
        setUserDailyLimits({ bkash: '', nagad: '', rocket: '', upay: '', cellfin: '', binance: '', bank: '' });
        fetchFullProfile(canonicalUserId);
        onUserUpdated?.();
      } else {
        setLimitsError(data?.message || data?.error || 'Failed to reset withdrawal limits.');
      }
    } catch (err) {
      setLimitsError(err?.message || 'Network error resetting withdrawal limits.');
    } finally {
      setIsSavingLimits(false);
    }
  };

  // Comprehensive status badge styling helper
  const renderStatusBadge = (status) => {
    const s = String(status || '').trim().toUpperCase();
    switch (s) {
      // Success states (Emerald)
      case 'ACTIVE':
        return <Badge variant="success" dot>Active</Badge>;
      case 'APPROVED':
      case 'VERIFIED':
        return <Badge variant="success" dot>Approved</Badge>;
      case 'PAID':
      case 'COMPLETED':
        return <Badge variant="success" dot>Paid</Badge>;
      case 'SUCCESS':
        return <Badge variant="success" dot>Success</Badge>;

      // Warning / In-flight states (Amber)
      case 'SUSPENDED':
        return <Badge variant="warning" dot>Suspended</Badge>;
      case 'PENDING':
      case 'PENDING_REVIEW':
        return <Badge variant="warning" dot>Pending Review</Badge>;
      case 'PENDING_VERIFICATION':
        return <Badge variant="warning" dot>Pending Verification</Badge>;
      case 'REQUESTED':
      case 'PROCESSING':
        return <Badge variant="warning" dot>Processing</Badge>;
      case 'IN_REVIEW':
      case 'UNDER_REVIEW':
        return <Badge variant="warning" dot>In Review</Badge>;

      // Danger / Reversal states (Rose)
      case 'BLOCKED':
        return <Badge variant="danger" dot>Blocked</Badge>;
      case 'REJECTED':
        return <Badge variant="danger" dot>Rejected</Badge>;
      case 'FAILED':
      case 'DENIED':
        return <Badge variant="danger" dot>Failed</Badge>;

      // Info / Refund states (Sky)
      case 'REFUNDED':
      case 'REVERSED':
        return <Badge variant="info" dot>Refunded</Badge>;

      // Muted / Inactive states (Slate)
      case 'INACTIVE':
      case 'DISMISSED':
        return <Badge variant="neutral" dot>Inactive</Badge>;

      default:
        return <Badge variant="neutral">{status || 'Unknown'}</Badge>;
    }
  };

  // Safe financial value helpers
  const finSummary = profile?.financial_summary || {};
  const availBdt = typeof finSummary.available_bdt === 'number'
    ? finSummary.available_bdt
    : (finSummary.available_paisa || 0) / 100;
  const pendingBdt = typeof finSummary.pending_bdt === 'number'
    ? finSummary.pending_bdt
    : typeof finSummary.reserved_bdt === 'number'
      ? finSummary.reserved_bdt
      : (finSummary.pending_paisa !== undefined
        ? finSummary.pending_paisa
        : (finSummary.reserved_paisa || 0)) / 100;
  const reservedBdt = pendingBdt;
  const lifetimeBdt = typeof finSummary.lifetime_paid_bdt === 'number'
    ? finSummary.lifetime_paid_bdt
    : (finSummary.lifetime_paid_paisa || 0) / 100;

  const ordersList = useMemo(() => {
    const raw = Array.isArray(profile?.orders) ? profile.orders : [];
    const seen = new Set();
    const result = [];
    for (const ord of raw) {
      const id = ord.order_code || ord.order_id || ord.id;
      if (!id || !seen.has(id)) {
        if (id) seen.add(id);
        result.push(ord);
      }
    }
    return result;
  }, [profile?.orders]);

  const withdrawalsList = useMemo(() => {
    const raw = Array.isArray(profile?.withdrawals) ? profile.withdrawals : [];
    const seen = new Set();
    const result = [];
    for (const w of raw) {
      const id = w.payout_code || w.id;
      if (!id || !seen.has(id)) {
        if (id) seen.add(id);
        result.push(w);
      }
    }
    return result;
  }, [profile?.withdrawals]);

  const todayCountsByMethod = useMemo(() => {
    const todayStr = new Date().toISOString().split('T')[0];
    const counts = { bkash: 0, nagad: 0, rocket: 0, upay: 0, cellfin: 0, binance: 0, bank: 0 };
    for (const w of withdrawalsList) {
      const createdAt = String(w.created_at || w.timestamp || '');
      if (createdAt.startsWith(todayStr)) {
        const m = String(w.method || w.payment_method || '').toLowerCase();
        if (m.includes('bkash')) counts.bkash++;
        else if (m.includes('nagad')) counts.nagad++;
        else if (m.includes('rocket')) counts.rocket++;
        else if (m.includes('upay')) counts.upay++;
        else if (m.includes('cellfin') || m.includes('ibbl')) counts.cellfin++;
        else if (m.includes('binance') || m.includes('usdt')) counts.binance++;
        else if (m.includes('bank')) counts.bank++;
      }
    }
    return counts;
  }, [withdrawalsList]);

  const transactionsList = useMemo(() => {
    const raw = Array.isArray(profile?.transactions) ? profile.transactions : [];
    const seen = new Set();
    const result = [];
    for (const tx of raw) {
      const id = tx.entry_code || tx.entry_id || tx.transaction_id || tx.id;
      if (!id || !seen.has(id)) {
        if (id) seen.add(id);
        result.push(tx);
      }
    }
    return result;
  }, [profile?.transactions]);
  const paymentMethods = profile?.payment_methods || {};
  const getNormalizedOrderStatus = (o) => {
    const fSt = String(o?.financial_status || '').trim().toUpperCase();
    if (o?.is_refunded || ['REVERSED', 'REFUNDED', 'VOIDED'].includes(fSt) || Number(o?.reversed_paisa || 0) > 0) {
      return 'REFUNDED';
    }
    const raw = String(o?.submission_status || o?.status || '').trim().toUpperCase();
    if (!raw && fSt === 'CREDITED') return 'APPROVED';
    return raw;
  };
  const isApprovedOrderStatus = (st) => ['APPROVED', 'COMPLETED', 'PROCESSED', 'VERIFIED', 'CREDITED', 'PAID'].includes(st);
  const isRejectedOrderStatus = (st) => ['REJECTED', 'DECLINED', 'EXPIRED', 'FAILED', 'CANCELLED', 'CANCELED', 'INVALID'].includes(st);
  const isPendingOrderStatus = (st) => ['PENDING', 'PENDING_REVIEW', 'PENDING_VERIFICATION', 'PROCESSING', 'SUBMITTED'].includes(st);
  const isRefundedOrderStatus = (st) => ['REFUNDED', 'RETURNED', 'REVERSED', 'VOIDED'].includes(st);

  const computedApprovedOrders = ordersList.filter((o) => isApprovedOrderStatus(getNormalizedOrderStatus(o))).length;
  const computedPendingOrders = ordersList.filter((o) => isPendingOrderStatus(getNormalizedOrderStatus(o))).length;
  const computedRejectedOrders = ordersList.filter((o) => isRejectedOrderStatus(getNormalizedOrderStatus(o))).length;
  const computedRefundedOrders = ordersList.filter((o) => isRefundedOrderStatus(getNormalizedOrderStatus(o))).length;

  const ordersSummary = profile?.orders_summary
    ? {
      ...profile.orders_summary,
      approved_orders:
        Number(profile.orders_summary.approved_orders || 0) > 0
          ? Number(profile.orders_summary.approved_orders)
          : computedApprovedOrders,
      rejected_orders:
        Number(profile.orders_summary.rejected_orders || 0) > 0
          ? Number(profile.orders_summary.rejected_orders)
          : computedRejectedOrders,
      pending_orders:
        Number(profile.orders_summary.pending_orders || 0) > 0
          ? Number(profile.orders_summary.pending_orders)
          : computedPendingOrders,
      refunded_orders:
        Number(profile.orders_summary.refunded_orders || 0) > 0
          ? Number(profile.orders_summary.refunded_orders)
          : computedRefundedOrders,
    }
    : {
      total_orders: ordersList.length,
      approved_orders: computedApprovedOrders,
      pending_orders: computedPendingOrders,
      rejected_orders: computedRejectedOrders,
      refunded_orders: computedRefundedOrders,
      total_reward_earned_bdt: ordersList
        .filter((o) => isApprovedOrderStatus(getNormalizedOrderStatus(o)))
        .reduce((sum, o) => sum + (o.reward_amount_bdt || (o.reward_minor || 0) / 100), 0),
      total_reward_earned_paisa: ordersList
        .filter((o) => isApprovedOrderStatus(getNormalizedOrderStatus(o)))
        .reduce((sum, o) => sum + (o.reward_minor || Math.round((o.reward_amount_bdt || 0) * 100)), 0),
    };
  const withdrawalsSummary = profile?.withdrawals_summary || {
    total_withdrawals: withdrawalsList.length,
    paid_withdrawals: withdrawalsList.filter((w) => String(w.status).toUpperCase() === 'PAID').length,
    pending_withdrawals: withdrawalsList.filter((w) => ['PENDING', 'PENDING_REVIEW'].includes(String(w.status).toUpperCase())).length,
    rejected_withdrawals: withdrawalsList.filter((w) => String(w.status).toUpperCase() === 'REJECTED').length,
    total_paid_bdt: withdrawalsList
      .filter((w) => String(w.status).toUpperCase() === 'PAID')
      .reduce((sum, w) => sum + (typeof w.amount_bdt === 'number' ? w.amount_bdt : (w.amount_minor || 0) / 100), 0),
    total_pending_bdt: withdrawalsList
      .filter((w) => ['PENDING', 'PENDING_REVIEW'].includes(String(w.status).toUpperCase()))
      .reduce((sum, w) => sum + (typeof w.amount_bdt === 'number' ? w.amount_bdt : (w.amount_minor || 0) / 100), 0),
  };
  const refundsSummary = profile?.refunds_summary || {
    total_refunds: (profile?.refunds || []).length,
    total_reversed_bdt: (profile?.refunds || []).reduce((sum, r) => sum + (r.reversed_bdt || (r.reversed_paisa || 0) / 100), 0),
    total_reversed_paisa: (profile?.refunds || []).reduce((sum, r) => sum + (r.reversed_paisa || Math.round((r.reversed_bdt || 0) * 100)), 0),
  };

  // Compile Comprehensive All Activity Feed
  const allActivity = useMemo(() => {
    if (!profile) return [];
    const events = [];

    // 1. Orders
    ordersList.forEach((ord, idx) => {
      const ordId = ord.order_code || ord.order_id || ord.id || `row-${idx}`;
      const itype = getOrderProductLabel(ord);
      const qtyUnits = getOrderUnits(ord);
      const st = String(ord.status || 'PENDING').toUpperCase();
      const rAmount = (() => {
        const bdtCandidates = [ord.reward_bdt, ord.reward_amount_bdt, ord.payout_bdt, ord.bdt_amount, ord.amount_bdt];
        for (const v of bdtCandidates) {
          if (v !== null && v !== undefined && Number(v) !== 0 && !Number.isNaN(Number(v))) return Number(v);
        }
        const minorCandidates = [ord.reward_amount_minor, ord.reward_amount_paisa, ord.reward_minor, ord.reward_paisa, ord.payout_minor, ord.payout_paisa, ord.amount_minor, ord.amount_paisa];
        for (const m of minorCandidates) {
          if (m !== null && m !== undefined && Number(m) !== 0 && !Number.isNaN(Number(m))) return Number(m) / 100;
        }
        return 0;
      })();
      events.push({
        id: `order-${ordId}-${idx}`,
        type: 'order',
        title: `Google Play Order: ${ord.order_id || ordId}`,
        itemType: itype,
        productAmount: qtyUnits,
        productLabel: `${formatOrderUnits(qtyUnits)} ${itype}`,
        status: st,
        amountBdt: rAmount,
        isCredit: true,
        timestamp: ord.created_at || ord.submitted_at || null,
        txId: ord.order_code || ord.order_id || null,
        raw: ord,
      });
    });

    // 2. Withdrawals
    withdrawalsList.forEach((w, idx) => {
      const wId = w.payout_code || w.id || w.payout_id || `row-${idx}`;
      const method = w.payment_method || w.method || w.payout_method || 'Payout';
      const st = String(w.status || 'PENDING').toUpperCase();
      const wAmount = (() => {
        const bdtCandidates = [w.amount_bdt, w.payout_bdt, w.bdt_amount, w.amount];
        for (const v of bdtCandidates) {
          if (v !== null && v !== undefined && Number(v) !== 0 && !Number.isNaN(Number(v))) return Number(v);
        }
        const minorCandidates = [w.amount_minor, w.amount_paisa, w.payout_minor, w.payout_paisa];
        for (const m of minorCandidates) {
          if (m !== null && m !== undefined && Number(m) !== 0 && !Number.isNaN(Number(m))) return Number(m) / 100;
        }
        return 0;
      })();
      events.push({
        id: `withdrawal-${wId}-${idx}`,
        type: 'withdrawal',
        title: `Withdrawal via ${method}`,
        status: st,
        amountBdt: wAmount,
        isCredit: false,
        account: w.wallet_masked || w.account_number_masked || w.recipient_wallet || null,
        txId: w.transaction_id || w.payout_code || w.id || null,
        rejectionReason: w.rejection_reason || null,
        timestamp: w.created_at || w.requested_at || null,
        raw: w,
      });
    });

    // 3. Transactions / Ledger
    transactionsList.forEach((tx, idx) => {
      const resolvedTxId = tx.entry_code || tx.entry_id || tx.transaction_id || tx.reference_id || tx.id || null;
      const rawType = String(tx.tx_type || tx.entry_type || tx.type || '').toUpperCase();
      const isCredit = rawType === 'CREDIT' || rawType.includes('CREDIT') || (tx.amount_minor || 0) > 0;
      const amt = tx.amount_bdt ?? (Math.abs(tx.amount_minor || tx.amount_paisa || 0) / 100);
      events.push({
        id: `tx-${resolvedTxId || 'entry'}-${idx}`,
        type: 'ledger',
        title: tx.description || tx.reason || `Ledger ${rawType || 'Transaction'}`,
        status: 'RECORDED',
        amountBdt: amt,
        isCredit,
        referenceId: tx.reference_id || null,
        txId: resolvedTxId,
        timestamp: tx.created_at || null,
        raw: tx,
      });
    });

    // 4. Refunds
    const refundsRaw = Array.isArray(profile?.refunds) ? profile.refunds : [];
    refundsRaw.forEach((ref, idx) => {
      const rId = ref.order_code || ref.order_id || ref.id || `row-${idx}`;
      const refAmt = ref.reversed_bdt ?? ((ref.reversed_paisa || 0) / 100);
      events.push({
        id: `refund-${rId}-${idx}`,
        type: 'refund',
        title: `Order Reversal Deduction: ${ref.order_id || rId}`,
        status: 'REFUNDED',
        amountBdt: refAmt,
        isCredit: false,
        txId: ref.order_id || ref.order_code || null,
        timestamp: ref.created_at || null,
        raw: ref,
      });
    });

    return events.sort((a, b) => {
      const timeA = a.timestamp ? new Date(a.timestamp).getTime() : 0;
      const timeB = b.timestamp ? new Date(b.timestamp).getTime() : 0;
      return timeB - timeA;
    });
  }, [profile, ordersList, withdrawalsList, transactionsList]);

  const filteredActivity = useMemo(() => {
    return allActivity.filter((evt) => {
      if (activityFilter !== 'all') {
        if (activityFilter === 'orders' && evt.type !== 'order') return false;
        if (activityFilter === 'withdrawals' && evt.type !== 'withdrawal') return false;
        if (activityFilter === 'ledger' && evt.type !== 'ledger') return false;
        if (activityFilter === 'refunds' && evt.type !== 'refund') return false;
      }
      if (activitySearch.trim()) {
        const q = activitySearch.toLowerCase();
        const matchTitle = (evt.title || '').toLowerCase().includes(q);
        const matchId = (evt.id || '').toLowerCase().includes(q);
        const matchStatus = (evt.status || '').toLowerCase().includes(q);
        const matchAccount = (evt.account || '').toLowerCase().includes(q);
        const matchTx = (evt.txId || '').toLowerCase().includes(q);
        return matchTitle || matchId || matchStatus || matchAccount || matchTx;
      }
      return true;
    });
  }, [allActivity, activityFilter, activitySearch]);

  const isMaskedView = profile?.privacy_mode === 'masked' || isAuditor || isSupportAgent;

  if (!isOpen) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="User Inspection Drawer"
      className="fixed inset-0 z-50 overflow-hidden"
    >
      {/* Backdrop */}
      <div
        className="fixed inset-0 bg-slate-900/60 backdrop-blur-xs transition-opacity animate-in fade-in duration-200"
        onClick={onClose}
      />

      <div className="fixed inset-y-0 right-0 max-w-full flex pl-0 sm:pl-10">
        {/* Sliding Drawer Container */}
        <div className="w-screen max-w-2xl md:max-w-3xl bg-white shadow-2xl flex flex-col h-full border-l border-slate-200 animate-in slide-in-from-right duration-300">

          {/* Header */}
          <div className="p-5 sm:p-6 border-b border-slate-200 bg-slate-50/70">
            <div className="flex items-start justify-between gap-4">
              <div className="flex items-center gap-3.5">
                <div className="w-12 h-12 rounded-2xl bg-brand-100 text-brand-700 flex items-center justify-center font-bold text-lg shadow-xs shrink-0">
                  {profile?.first_name ? profile.first_name[0].toUpperCase() : 'U'}
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="text-lg font-bold text-slate-900 tracking-tight">
                      {profile ? (
                        profile.display_name || `${profile.first_name || ''} ${profile.last_name || ''}`.trim() || (profile.username ? `@${String(profile.username).replace(/^@/, '')}` : null) || `User ${canonicalUserId}`
                      ) : canonicalUserId ? (
                        `User: ${canonicalUserId}`
                      ) : (
                        'User Profile'
                      )}
                    </h2>
                    {profile && renderStatusBadge(profile.status || profile.account_status)}
                  </div>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500 mt-1">
                    <span className="font-mono text-slate-700 font-semibold">
                      ID: {canonicalUserId || 'N/A'}
                    </span>
                    {profile?.username && (
                      <span className="text-brand-600 font-medium">@{String(profile.username).replace(/^@/, '')}</span>
                    )}
                    {profile?.created_at && (
                      <span className="flex items-center gap-1 text-slate-400">
                        <Calendar className="w-3 h-3" />
                        Joined {profile.created_at.split('T')[0]}
                      </span>
                    )}
                  </div>
                </div>
              </div>

              {/* Action Buttons: Refresh & Close */}
              <div className="flex items-center gap-2 shrink-0">
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => canonicalUserId && fetchFullProfile(canonicalUserId)}
                  disabled={loading || !canonicalUserId}
                  title="Reload Profile"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
                </Button>
                <button
                  type="button"
                  onClick={onClose}
                  className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-200/60 transition-colors"
                  aria-label="Close user inspection drawer"
                >
                  <X className="w-5 h-5" />
                </button>
              </div>
            </div>

            {/* Privacy & Role Status Bar */}
            <div className="mt-4 pt-3 border-t border-slate-200/80 flex items-center justify-between text-xs">
              <div className="flex items-center gap-2">
                <span className="text-slate-500 font-medium">Inspector Role:</span>
                <Badge
                  variant={isSuperAdmin ? 'primary' : isAuditor ? 'warning' : 'neutral'}
                  size="sm"
                >
                  {effectiveRole.toUpperCase().replace('_', ' ')}
                </Badge>
              </div>
              <div className="flex items-center gap-1.5 font-medium">
                {isMaskedView ? (
                  <span className="inline-flex items-center gap-1 text-amber-700 bg-amber-50 px-2.5 py-0.5 rounded-full border border-amber-200 text-[11px]">
                    <Lock className="w-3 h-3" />
                    Role-Based Privacy Masking (Masked)
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1 text-emerald-700 bg-emerald-50 px-2.5 py-0.5 rounded-full border border-emerald-200 text-[11px]">
                    <ShieldCheck className="w-3 h-3" />
                    Super Admin Unmasked View
                  </span>
                )}
              </div>
            </div>
          </div>

          {/* Tab Navigation */}
          <div className="border-b border-slate-200 bg-white px-4 sm:px-6 overflow-x-auto scrollbar-none flex gap-1">
            {DRAWER_TABS.map((tab) => {
              const TabIcon = tab.icon;
              const isActive = activeTab === tab.key;
              return (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => setActiveTab(tab.key)}
                  className={`
                    flex items-center gap-1.5 py-3 px-3 border-b-2 text-xs font-semibold whitespace-nowrap transition-colors
                    ${isActive
                      ? 'border-brand-600 text-brand-600'
                      : 'border-transparent text-slate-600 hover:text-slate-900 hover:border-slate-300'
                    }
                  `}
                >
                  <TabIcon className="w-3.5 h-3.5" />
                  <span>{tab.label}</span>
                  {tab.key === 'notes' && notes.length > 0 && (
                    <span className="ml-1 px-1.5 py-0.2 rounded-full text-[10px] bg-slate-100 text-slate-600">
                      {notes.length}
                    </span>
                  )}
                  {tab.key === 'disputes' && disputes.length > 0 && (
                    <span className="ml-1 px-1.5 py-0.2 rounded-full text-[10px] bg-amber-100 text-amber-700 font-bold">
                      {disputes.length}
                    </span>
                  )}
                </button>
              );
            })}
          </div>

          {/* Feedback Banners */}
          {actionSuccess && (
            <div className="p-4 bg-emerald-50 border-b border-emerald-200">
              <AlertBanner
                variant="success"
                title="Action Successful"
                message={actionSuccess}
                onDismiss={() => setActionSuccess(null)}
              />
            </div>
          )}

          {error && (
            <div className="p-4 bg-rose-50 border-b border-rose-200">
              <AlertBanner
                variant="error"
                title="Profile Query Notice"
                message={error}
                onDismiss={() => setError(null)}
              />
            </div>
          )}

          {/* Drawer Body Content */}
          <div className="flex-1 overflow-y-auto p-5 sm:p-6 space-y-6">
            {loading ? (
              <div className="py-20 flex flex-col items-center justify-center">
                <LoadingSpinner size="lg" text="Retrieving complete user profile & audit ledger..." />
              </div>
            ) : !profile ? (
              <div className="py-16 text-center">
                <AlertCircle className="w-10 h-10 text-slate-300 mx-auto mb-3" />
                <h3 className="text-sm font-semibold text-slate-800">No profile data available</h3>
                <p className="text-xs text-slate-500 mt-1">
                  {canonicalUserId
                    ? `Unable to load details for user ID: ${canonicalUserId}`
                    : 'No valid user identifier was selected.'}
                </p>
                {canonicalUserId && (
                  <Button size="sm" variant="outline" className="mt-4" onClick={() => fetchFullProfile(canonicalUserId)}>
                    Retry Query
                  </Button>
                )}
              </div>
            ) : (
              <>
                {/* TAB 1: OVERVIEW */}
                {activeTab === 'overview' && (
                  <div className="space-y-6">
                    {/* Financial Metric Cards */}
                    <div>
                      <h3 className="text-xs font-bold text-slate-500 uppercase tracking-wider mb-3">
                        Financial Standing (Double-Entry Authoritative)
                      </h3>
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                        <div className="bg-slate-50 rounded-xl p-3.5 border border-slate-200">
                          <span className="text-[11px] text-slate-500 block font-medium">Available Vault</span>
                          <span className="text-lg font-bold text-slate-900 mt-1 block">
                            ৳{availBdt.toFixed(2)} BDT
                          </span>
                          <span className="text-[10px] text-slate-400 font-mono">
                            {finSummary.available_paisa ?? Math.round(availBdt * 100)} paisa
                          </span>
                        </div>

                        <div className="bg-slate-50 rounded-xl p-3.5 border border-slate-200">
                          <span className="text-[11px] text-slate-500 block font-medium">Pending Payouts</span>
                          <span className="text-lg font-bold text-amber-700 mt-1 block">
                            ৳{pendingBdt.toFixed(2)} BDT
                          </span>
                          <span className="text-[10px] text-slate-400 font-mono">
                            {finSummary.pending_paisa ?? finSummary.reserved_paisa ?? Math.round(pendingBdt * 100)} paisa
                          </span>
                        </div>

                        <div className="bg-slate-50 rounded-xl p-3.5 border border-slate-200">
                          <span className="text-[11px] text-slate-500 block font-medium">Lifetime Disbursed</span>
                          <span className="text-lg font-bold text-emerald-700 mt-1 block">
                            ৳{lifetimeBdt.toFixed(2)} BDT
                          </span>
                          <span className="text-[10px] text-slate-400 font-mono">
                            {finSummary.lifetime_paid_paisa ?? Math.round(lifetimeBdt * 100)} paisa
                          </span>
                        </div>
                      </div>

                      {/* Real-Bot Live Product Breakdown & Valuation */}
                      <div className="mt-3 p-3.5 bg-gradient-to-r from-slate-50 via-indigo-50/30 to-blue-50/30 rounded-xl border border-slate-200">
                        <div className="flex flex-wrap items-center justify-between gap-2 mb-2.5">
                          <span className="text-xs font-bold text-slate-800 flex items-center gap-1.5">
                            <span className="text-sm">🤖</span> Real-Bot Live Product Breakdown
                          </span>
                          <span className="text-xs font-bold text-brand-700 font-mono bg-white/90 px-2 py-0.5 rounded-md border border-slate-200">
                            Bot Valuation: ৳{(profile?.calculated_product_reward_bdt ?? finSummary?.calculated_product_reward_bdt ?? ((profile?.available_gpc || 0) * (profile?.effective_rates?.effective_gpc_rate || 80.0) + (profile?.available_coupon || 0) * (profile?.effective_rates?.effective_coupon_rate || 70.0))).toFixed(2)} BDT
                          </span>
                        </div>
                        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-center text-xs">
                          <button
                            type="button"
                            onClick={() => setItemTypeModal('AVAILABLE_GPC')}
                            className="bg-white p-2 rounded-lg border border-slate-200/80 shadow-2xs hover:border-blue-300 hover:bg-blue-50/40 transition-all cursor-pointer text-center"
                            title="Click to view Available GPC order details"
                          >
                            <span className="text-[10px] text-slate-500 block font-medium">Available GPC</span>
                            <span className="font-bold text-blue-700 text-sm mt-0.5 block">
                              {formatOrderUnits(profile?.available_gpc ?? finSummary?.available_gpc ?? 0)} <span className="text-[10px] font-normal text-slate-500">units</span>
                            </span>
                            <span className="text-[9px] text-blue-600/80 font-medium block mt-0.5">View details →</span>
                          </button>
                          <button
                            type="button"
                            onClick={() => setItemTypeModal('AVAILABLE_COUPON')}
                            className="bg-white p-2 rounded-lg border border-slate-200/80 shadow-2xs hover:border-purple-300 hover:bg-purple-50/40 transition-all cursor-pointer text-center"
                            title="Click to view Available Coupon order details"
                          >
                            <span className="text-[10px] text-slate-500 block font-medium">Available Coupon</span>
                            <span className="font-bold text-purple-700 text-sm mt-0.5 block">
                              {formatOrderUnits(profile?.available_coupon ?? finSummary?.available_coupon ?? 0)} <span className="text-[10px] font-normal text-slate-500">units</span>
                            </span>
                            <span className="text-[9px] text-purple-600/80 font-medium block mt-0.5">View details →</span>
                          </button>
                          <button
                            type="button"
                            onClick={() => setItemTypeModal('REFUNDED_GPC')}
                            className="bg-white p-2 rounded-lg border border-slate-200/80 shadow-2xs hover:border-rose-300 hover:bg-rose-50/40 transition-all cursor-pointer text-center"
                            title="Click to view Refunded GPC order details"
                          >
                            <span className="text-[10px] text-slate-500 block font-medium">Refunded GPC</span>
                            <span className="font-bold text-rose-600 text-sm mt-0.5 block">
                              {formatOrderUnits(profile?.refunded_gpc ?? finSummary?.refunded_gpc ?? 0)} <span className="text-[10px] font-normal text-slate-500">units</span>
                            </span>
                            <span className="text-[9px] text-rose-600/80 font-medium block mt-0.5">View details →</span>
                          </button>
                          <button
                            type="button"
                            onClick={() => setItemTypeModal('REFUNDED_COUPON')}
                            className="bg-white p-2 rounded-lg border border-slate-200/80 shadow-2xs hover:border-rose-300 hover:bg-rose-50/40 transition-all cursor-pointer text-center"
                            title="Click to view Refunded Coupon order details"
                          >
                            <span className="text-[10px] text-slate-500 block font-medium">Refunded Coupon</span>
                            <span className="font-bold text-rose-600 text-sm mt-0.5 block">
                              {formatOrderUnits(profile?.refunded_coupon ?? finSummary?.refunded_coupon ?? 0)} <span className="text-[10px] font-normal text-slate-500">units</span>
                            </span>
                            <span className="text-[9px] text-rose-600/80 font-medium block mt-0.5">View details →</span>
                          </button>
                        </div>
                      </div>

                      {/* Quick Administrative Action Bar */}
                      <div className="flex flex-wrap items-center gap-2 mt-3 pt-3 border-t border-slate-200">
                        {canAdjustBalance && (
                          <Button
                            size="xs"
                            variant="primary"
                            icon={DollarSign}
                            onClick={() => {
                              setActiveTab('actions');
                              setAdjustmentDirection('CREDIT');
                            }}
                          >
                            Adjust Reward / Balance
                          </Button>
                        )}
                        {canModifyStatus && (
                          <Button
                            size="xs"
                            variant="outline"
                            icon={Sliders}
                            onClick={() => {
                              setActiveTab('actions');
                            }}
                          >
                            Change Standing Status
                          </Button>
                        )}
                        {canManageNotes && (
                          <Button
                            size="xs"
                            variant="ghost"
                            icon={MessageSquare}
                            onClick={() => setActiveTab('notes')}
                          >
                            Add Internal Note
                          </Button>
                        )}
                      </div>
                    </div>

                    {/* User-Specific Rate Override Card ("Users Wise Rate") */}
                    <div className="bg-slate-50 rounded-xl p-4 border border-slate-200 space-y-3">
                      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                        <div>
                          <h4 className="text-xs font-bold text-slate-800 flex items-center gap-1.5">
                            <Sliders className="w-3.5 h-3.5 text-brand-600" />
                            User-Wise Custom Reward Rates
                          </h4>
                          <p className="text-[11px] text-slate-500 mt-0.5">
                            Increase, decrease, or toggle custom reward rates for this user. Overrides global defaults for this user only.
                          </p>
                        </div>
                        {profile?.custom_rate_enabled ? (
                          <Badge variant="success" size="sm" dot>
                            Custom Rates Active
                          </Badge>
                        ) : (
                          <Badge variant="neutral" size="sm">
                            Global Default Rates (৳{(profile?.effective_rates?.default_gpc_usd ?? 80.00).toFixed(2)} GPC / ৳{(profile?.effective_rates?.default_coupon_usd ?? 70.00).toFixed(2)} Coupon)
                          </Badge>
                        )}
                      </div>

                      <div className="text-[11px] text-slate-600 bg-white p-2.5 rounded-lg border border-slate-200/80 flex flex-wrap items-center gap-x-4 gap-y-1">
                        <span>Current Effective Rates:</span>
                        <span className="font-semibold text-brand-700">GPC: ৳{(profile?.effective_rates?.effective_gpc_rate ?? 80.00).toFixed(2)}</span>
                        <span className="font-semibold text-purple-700">Coupon: ৳{(profile?.effective_rates?.effective_coupon_rate ?? 70.00).toFixed(2)}</span>
                        {profile?.custom_rate_bdt && (
                          <span className="font-semibold text-emerald-700">Master: ৳{Number(profile.custom_rate_bdt).toFixed(2)}</span>
                        )}
                      </div>

                      {rateError && (
                        <div className="text-xs text-rose-600 bg-rose-50 border border-rose-200 p-2 rounded-lg">
                          {rateError}
                        </div>
                      )}
                      {rateSuccess && (
                        <div className="text-xs text-emerald-700 bg-emerald-50 border border-emerald-200 p-2 rounded-lg">
                          {rateSuccess}
                        </div>
                      )}

                      {/* 2 User Rate Inputs: GPC, Coupon */}
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
                        {/* GPC Custom Rate */}
                        <div className="bg-white p-2.5 rounded-lg border border-slate-200 space-y-1.5">
                          <label className="text-[10px] uppercase font-bold text-blue-600 block">
                            GPC Rate (BDT)
                          </label>
                          <div className="relative">
                            <span className="absolute left-2.5 top-1.5 text-xs font-bold text-slate-400">৳</span>
                            <input
                              type="number"
                              step="0.01"
                              min="0.01"
                              placeholder="e.g. 165.00"
                              value={customGpcRateInput}
                              onChange={(e) => setCustomGpcRateInput(e.target.value)}
                              className="w-full text-xs pl-6 pr-2 py-1 border border-slate-300 rounded-md focus:ring-1 focus:ring-brand-500 font-mono"
                            />
                          </div>
                          <div className="flex items-center gap-1 justify-between pt-0.5">
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setCustomGpcRateInput, customGpcRateInput, -5, 0.01, 0.01)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              -5
                            </button>
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setCustomGpcRateInput, customGpcRateInput, -1, 0.01, 0.01)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              -1
                            </button>
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setCustomGpcRateInput, customGpcRateInput, 1, 0.01, 0.01)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              +1
                            </button>
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setCustomGpcRateInput, customGpcRateInput, 5, 0.01, 0.01)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              +5
                            </button>
                          </div>
                        </div>

                        {/* Coupon Custom Rate */}
                        <div className="bg-white p-2.5 rounded-lg border border-slate-200 space-y-1.5">
                          <label className="text-[10px] uppercase font-bold text-purple-600 block">
                            Coupon Rate (BDT)
                          </label>
                          <div className="relative">
                            <span className="absolute left-2.5 top-1.5 text-xs font-bold text-slate-400">৳</span>
                            <input
                              type="number"
                              step="0.01"
                              min="0.01"
                              placeholder="e.g. 145.00"
                              value={customCouponRateInput}
                              onChange={(e) => setCustomCouponRateInput(e.target.value)}
                              className="w-full text-xs pl-6 pr-2 py-1 border border-slate-300 rounded-md focus:ring-1 focus:ring-brand-500 font-mono"
                            />
                          </div>
                          <div className="flex items-center gap-1 justify-between pt-0.5">
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setCustomCouponRateInput, customCouponRateInput, -5, 0.01, 0.01)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              -5
                            </button>
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setCustomCouponRateInput, customCouponRateInput, -1, 0.01, 0.01)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              -1
                            </button>
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setCustomCouponRateInput, customCouponRateInput, 1, 0.01, 0.01)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              +1
                            </button>
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setCustomCouponRateInput, customCouponRateInput, 5, 0.01, 0.01)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              +5
                            </button>
                          </div>
                        </div>
                      </div>

                      {/* Rate Actions */}
                      <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-200">
                        <div className="flex items-center gap-2">
                          <Button
                            size="sm"
                            variant={customRateEnabled ? 'outline' : 'secondary'}
                            onClick={handleToggleCustomRate}
                            disabled={isSavingRate}
                          >
                            {customRateEnabled ? 'Disable Custom Rates' : 'Enable Custom Rates'}
                          </Button>
                          {(profile?.custom_rate_enabled || profile?.custom_rate_bdt || profile?.custom_gpc_rate_bdt || profile?.custom_coupon_rate_bdt) && (
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={handleResetCustomRate}
                              disabled={isSavingRate}
                            >
                              Reset to Defaults
                            </Button>
                          )}
                        </div>
                        <Button
                          size="sm"
                          variant="primary"
                          onClick={handleSaveCustomRate}
                          disabled={isSavingRate || (!customGpcRateInput && !customCouponRateInput)}
                        >
                          {isSavingRate ? 'Saving...' : 'Save Rates'}
                        </Button>
                      </div>
                    </div>

                    {/* User-Wise Withdrawal Limits Override */}
                    <div className="bg-slate-50 rounded-xl p-4 border border-slate-200 space-y-3">
                      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                        <div>
                          <h4 className="text-xs font-bold text-slate-800 flex items-center gap-1.5">
                            <CreditCard className="w-3.5 h-3.5 text-indigo-600" />
                            User Daily Withdrawal Limits & Quotas
                          </h4>
                          <p className="text-[11px] text-slate-500 mt-0.5">
                            Configure minimum & maximum withdrawal bounds and daily count limits (0 or empty = Global Defaults).
                          </p>
                        </div>
                        <Badge variant="neutral" size="sm">
                          User Overrides
                        </Badge>
                      </div>

                      {limitsError && (
                        <div className="text-xs text-rose-600 bg-rose-50 border border-rose-200 p-2 rounded-lg">
                          {limitsError}
                        </div>
                      )}
                      {limitsSuccess && (
                        <div className="text-xs text-emerald-700 bg-emerald-50 border border-emerald-200 p-2 rounded-lg">
                          {limitsSuccess}
                        </div>
                      )}

                      {/* Row 1: Min, Max Amount Bounds & Overall Daily Limit */}
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-1">
                        {/* Minimum Withdrawal BDT */}
                        <div className="bg-white p-2.5 rounded-lg border border-slate-200 space-y-1.5">
                          <label className="text-[10px] uppercase font-bold text-slate-600 block">
                            Min Withdrawal (BDT)
                          </label>
                          <div className="relative">
                            <span className="absolute left-2.5 top-1.5 text-xs font-bold text-slate-400">৳</span>
                            <input
                              type="number"
                              min="0"
                              step="1"
                              placeholder="0 = Global Min"
                              value={userMinWithdrawal}
                              onChange={(e) => setUserMinWithdrawal(e.target.value)}
                              className="w-full text-xs pl-6 pr-2 py-1 border border-slate-300 rounded-md focus:ring-1 focus:ring-brand-500 font-mono"
                            />
                          </div>
                          <div className="flex items-center gap-1 justify-between pt-0.5">
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setUserMinWithdrawal, userMinWithdrawal, -50, 0, 1)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              -50
                            </button>
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setUserMinWithdrawal, userMinWithdrawal, -10, 0, 1)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              -10
                            </button>
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setUserMinWithdrawal, userMinWithdrawal, 10, 0, 1)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              +10
                            </button>
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setUserMinWithdrawal, userMinWithdrawal, 50, 0, 1)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              +50
                            </button>
                          </div>
                        </div>

                        {/* Maximum Withdrawal BDT */}
                        <div className="bg-white p-2.5 rounded-lg border border-slate-200 space-y-1.5">
                          <label className="text-[10px] uppercase font-bold text-slate-600 block">
                            Max Withdrawal (BDT)
                          </label>
                          <div className="relative">
                            <span className="absolute left-2.5 top-1.5 text-xs font-bold text-slate-400">৳</span>
                            <input
                              type="number"
                              min="0"
                              step="1"
                              placeholder="0 = Global Max"
                              value={userMaxWithdrawal}
                              onChange={(e) => setUserMaxWithdrawal(e.target.value)}
                              className="w-full text-xs pl-6 pr-2 py-1 border border-slate-300 rounded-md focus:ring-1 focus:ring-brand-500 font-mono"
                            />
                          </div>
                          <div className="flex items-center gap-1 justify-between pt-0.5">
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setUserMaxWithdrawal, userMaxWithdrawal, -500, 0, 1)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              -500
                            </button>
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setUserMaxWithdrawal, userMaxWithdrawal, -100, 0, 1)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              -100
                            </button>
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setUserMaxWithdrawal, userMaxWithdrawal, 100, 0, 1)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              +100
                            </button>
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setUserMaxWithdrawal, userMaxWithdrawal, 500, 0, 1)}
                              className="px-1.5 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              +500
                            </button>
                          </div>
                        </div>

                        {/* Overall Daily Limit Count */}
                        <div className="bg-white p-2.5 rounded-lg border border-slate-200 space-y-1.5">
                          <label className="text-[10px] uppercase font-bold text-indigo-600 block">
                            Daily Payout Count
                          </label>
                          <input
                            type="number"
                            min="0"
                            step="1"
                            placeholder="0 = Unlimited"
                            value={userOverallDailyLimit}
                            onChange={(e) => setUserOverallDailyLimit(e.target.value)}
                            className="w-full text-xs px-2.5 py-1 border border-slate-300 rounded-md focus:ring-1 focus:ring-brand-500 font-mono"
                          />
                          <div className="flex items-center gap-1 justify-end pt-0.5">
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setUserOverallDailyLimit, userOverallDailyLimit, -1, 0, 1)}
                              className="px-2 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              -1
                            </button>
                            <button
                              type="button"
                              onClick={() => adjustNumeric(setUserOverallDailyLimit, userOverallDailyLimit, 1, 0, 1)}
                              className="px-2 py-0.5 text-[10px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                            >
                              +1
                            </button>
                          </div>
                        </div>
                      </div>

                      {/* Row 2: Per-Method Daily Limits */}
                      <div className="pt-2">
                        <label className="text-[10px] uppercase font-bold text-slate-500 block mb-1.5">
                          Per-Method Daily Limit Overrides (0 = Unlimited / Global)
                        </label>
                        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                          {[
                            { key: 'bkash', label: 'bKash' },
                            { key: 'nagad', label: 'Nagad' },
                            { key: 'rocket', label: 'Rocket' },
                            { key: 'upay', label: 'Upay' },
                            { key: 'cellfin', label: 'Cellfin' },
                            { key: 'binance', label: 'Binance' },
                            { key: 'bank', label: 'Bank' },
                          ].map((m) => (
                            <div key={m.key} className="bg-white p-2 rounded-lg border border-slate-200">
                              <div className="flex items-center justify-between mb-1">
                                <span className="text-[10px] uppercase font-bold text-slate-600 block">
                                  {m.label}
                                </span>
                                <span className="text-[9px] font-mono text-slate-400">
                                  Today: {todayCountsByMethod[m.key]}
                                </span>
                              </div>
                              <input
                                type="number"
                                min="0"
                                step="1"
                                placeholder="0 = Global"
                                value={userDailyLimits[m.key] ?? ''}
                                onChange={(e) => setUserDailyLimits({ ...userDailyLimits, [m.key]: e.target.value })}
                                className="w-full text-xs px-2 py-1 border border-slate-300 rounded-md focus:ring-1 focus:ring-brand-500 font-mono"
                              />
                              <div className="flex items-center justify-end gap-1 mt-1">
                                <button
                                  type="button"
                                  onClick={() => adjustMethodLimit(m.key, -1)}
                                  className="px-1.5 py-0.2 text-[9px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                                >
                                  -1
                                </button>
                                <button
                                  type="button"
                                  onClick={() => adjustMethodLimit(m.key, 1)}
                                  className="px-1.5 py-0.2 text-[9px] font-bold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded"
                                >
                                  +1
                                </button>
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>

                      {/* Limits Actions */}
                      <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-200">
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={handleResetWithdrawalLimits}
                          disabled={isSavingLimits}
                        >
                          Reset Limits to Global
                        </Button>
                        <Button
                          size="sm"
                          variant="primary"
                          onClick={handleSaveDailyLimits}
                          disabled={isSavingLimits}
                        >
                          {isSavingLimits ? 'Saving Limits...' : 'Save Withdrawal Limits'}
                        </Button>
                      </div>
                    </div>

                    {/* Orders Summary Cards */}
                    <div>
                      <h3 className="text-xs font-bold text-slate-500 uppercase tracking-wider mb-3">
                        Google Play Orders Activity
                      </h3>
                      <div className="grid grid-cols-3 gap-3 text-center">
                        <div className="p-3 bg-slate-50 rounded-xl border border-slate-200">
                          <span className="text-xl font-bold text-slate-900">{ordersSummary.total_orders || 0}</span>
                          <span className="text-[11px] text-slate-500 block mt-0.5">Total Orders</span>
                        </div>
                        <div className="p-3 bg-emerald-50 rounded-xl border border-emerald-200">
                          <span className="text-xl font-bold text-emerald-700">{ordersSummary.approved_orders || 0}</span>
                          <span className="text-[11px] text-emerald-700 block mt-0.5">Approved</span>
                        </div>
                        <div className="p-3 bg-rose-50 rounded-xl border border-rose-200">
                          <span className="text-xl font-bold text-rose-700">{ordersSummary.rejected_orders || 0}</span>
                          <span className="text-[11px] text-rose-700 block mt-0.5">Rejected</span>
                        </div>
                      </div>

                      {/* Clickable GPC and Coupon Counts */}
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mt-3">
                        <button
                          type="button"
                          onClick={() => setItemTypeModal('GPC')}
                          className="p-3 bg-gradient-to-r from-blue-50/80 to-indigo-50/80 hover:from-blue-100 hover:to-indigo-100 rounded-xl border border-blue-200 text-left transition-all group flex items-center justify-between cursor-pointer"
                        >
                          <div>
                            <span className="text-[11px] font-semibold text-blue-700 flex items-center gap-1">
                              🎮 Submitted GPC Orders
                            </span>
                            <span className="text-xl font-bold text-slate-900 mt-0.5 block">
                              {ordersSummary.gpc_count ?? ordersList.filter(o => !String(o.item_type || o.category || '').toUpperCase().includes('COUPON')).length}
                            </span>
                            <span className="text-[10px] text-blue-600 font-medium group-hover:underline">
                              Click to view submitted GPC order IDs →
                            </span>
                          </div>
                          <Badge variant="purple" size="sm">GPC</Badge>
                        </button>

                        <button
                          type="button"
                          onClick={() => setItemTypeModal('COUPON')}
                          className="p-3 bg-gradient-to-r from-purple-50/80 to-pink-50/80 hover:from-purple-100 hover:to-pink-100 rounded-xl border border-purple-200 text-left transition-all group flex items-center justify-between cursor-pointer"
                        >
                          <div>
                            <span className="text-[11px] font-semibold text-purple-700 flex items-center gap-1">
                              🎟️ Submitted Coupon Orders
                            </span>
                            <span className="text-xl font-bold text-slate-900 mt-0.5 block">
                              {ordersSummary.coupon_count ?? ordersList.filter(o => String(o.item_type || o.category || '').toUpperCase().includes('COUPON')).length}
                            </span>
                            <span className="text-[10px] text-purple-600 font-medium group-hover:underline">
                              Click to view submitted Coupon order IDs →
                            </span>
                          </div>
                          <Badge variant="cyan" size="sm">Coupon</Badge>
                        </button>
                      </div>
                    </div>

                    {/* Withdrawals Summary Breakdown */}
                    <div className="bg-slate-50 rounded-xl p-4 border border-slate-200 space-y-3">
                      <div className="flex items-center justify-between">
                        <h4 className="text-xs font-bold text-slate-800 flex items-center gap-1.5">
                          <Wallet className="w-3.5 h-3.5 text-brand-600" />
                          Withdrawals & Payouts Breakdown
                        </h4>
                        <Badge variant="neutral" size="sm">
                          {withdrawalsSummary.total_withdrawals} Requests
                        </Badge>
                      </div>
                      <div className="grid grid-cols-3 gap-2 text-center text-xs pt-1">
                        <div className="p-2.5 bg-emerald-50 rounded-lg border border-emerald-100">
                          <span className="text-[10px] text-emerald-600 uppercase font-semibold block">Paid Disbursals</span>
                          <span className="font-bold text-emerald-800 text-sm block mt-0.5">
                            ৳{(withdrawalsSummary.total_paid_bdt || 0).toFixed(2)}
                          </span>
                          <span className="text-[10px] text-emerald-600 block">
                            {withdrawalsSummary.paid_withdrawals} paid
                          </span>
                        </div>
                        <div className="p-2.5 bg-amber-50 rounded-lg border border-amber-100">
                          <span className="text-[10px] text-amber-600 uppercase font-semibold block">Pending Queue</span>
                          <span className="font-bold text-amber-800 text-sm block mt-0.5">
                            ৳{(withdrawalsSummary.total_pending_bdt || 0).toFixed(2)}
                          </span>
                          <span className="text-[10px] text-amber-600 block">
                            {withdrawalsSummary.pending_withdrawals} pending
                          </span>
                        </div>
                        <div className="p-2.5 bg-rose-50 rounded-lg border border-rose-100">
                          <span className="text-[10px] text-rose-600 uppercase font-semibold block">Rejected</span>
                          <span className="font-bold text-rose-800 text-sm block mt-0.5">
                            {withdrawalsSummary.rejected_withdrawals}
                          </span>
                          <span className="text-[10px] text-rose-600 block">
                            declined
                          </span>
                        </div>
                      </div>
                    </div>

                    {/* Refunds & Reversals Breakdown */}
                    <div className="bg-slate-50 rounded-xl p-4 border border-slate-200 space-y-3">
                      <div className="flex items-center justify-between">
                        <h4 className="text-xs font-bold text-slate-800 flex items-center gap-1.5">
                          <RotateCcw className="w-3.5 h-3.5 text-rose-600" />
                          Refunds & Reversals Breakdown
                        </h4>
                        <Badge variant={refundsSummary.total_refunds > 0 ? 'danger' : 'neutral'} size="sm">
                          {refundsSummary.total_refunds} Cases
                        </Badge>
                      </div>
                      <div className="grid grid-cols-2 gap-3 text-xs pt-1">
                        <div>
                          <span className="text-slate-400 block text-[11px]">Total Refund / Returned Cases</span>
                          <span className="font-mono font-semibold text-slate-800 text-sm">
                            {refundsSummary.total_refunds} cases
                          </span>
                        </div>
                        <div>
                          <span className="text-slate-400 block text-[11px]">Total Reversed Rewards</span>
                          <span className="font-mono font-bold text-rose-600 text-sm">
                            ৳{(refundsSummary.total_reversed_bdt || 0).toFixed(2)} BDT
                          </span>
                        </div>
                      </div>
                    </div>

                    {/* Referral & Growth Metrics */}
                    <div className="bg-slate-50 rounded-xl p-4 border border-slate-200 space-y-3">
                      <div className="flex items-center justify-between">
                        <h4 className="text-xs font-bold text-slate-800 flex items-center gap-1.5">
                          <Share2 className="w-3.5 h-3.5 text-brand-600" />
                          Referral Network & Affiliations
                        </h4>
                        <Badge variant="neutral" size="sm">
                          {profile?.referrals?.referral_count ?? 0} Referrals
                        </Badge>
                      </div>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                        <div>
                          <span className="text-slate-400 block text-[11px]">User Referral Code</span>
                          <span className="font-mono font-semibold text-slate-800">
                            {profile?.referrals?.referral_code || profile?.referral_code || 'None'}
                          </span>
                        </div>
                        <div>
                          <span className="text-slate-400 block text-[11px]">Referred By</span>
                          <span className="font-mono font-semibold text-slate-800">
                            {profile?.referrals?.referred_by || profile?.referred_by || 'Organic Signup'}
                          </span>
                        </div>
                      </div>
                    </div>

                    {/* System & Identity Details */}
                    <div className="bg-slate-50 rounded-xl p-4 border border-slate-200 space-y-2 text-xs">
                      <h4 className="text-xs font-bold text-slate-800">System Identification</h4>
                      <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 pt-1">
                        <div>
                          <span className="text-slate-400 block text-[11px]">Telegram ID</span>
                          <span className="font-mono text-slate-900 font-semibold">{profile.telegram_id || profile.user_id}</span>
                        </div>
                        <div>
                          <span className="text-slate-400 block text-[11px]">App Language</span>
                          <span className="text-slate-800 font-semibold uppercase">{profile.language || 'EN'}</span>
                        </div>
                        <div>
                          <span className="text-slate-400 block text-[11px]">Standing Status</span>
                          <span className="font-semibold text-slate-900">{profile.status || profile.account_status}</span>
                        </div>
                      </div>
                    </div>
                  </div>
                )}

                {/* TAB: ALL ACTIVITY STREAM */}
                {activeTab === 'activity' && (
                  <div className="space-y-4">
                    {/* Header & Controls */}
                    <div className="bg-slate-50 border border-slate-200 rounded-xl p-3 sm:p-4">
                      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                        <div>
                          <h4 className="text-xs font-bold text-slate-900 flex items-center gap-1.5">
                            <Activity className="w-4 h-4 text-brand-600" />
                            Complete User Activity Stream
                          </h4>
                          <p className="text-[11px] text-slate-500 mt-0.5">
                            Unified chronological timeline of orders, withdrawals, ledger transactions, and refunds.
                          </p>
                        </div>
                        <div className="text-xs text-slate-500 font-medium">
                          Showing <span className="font-bold text-slate-800">{filteredActivity.length}</span> of {allActivity.length} total events
                        </div>
                      </div>

                      {/* Filter Tabs & Search */}
                      <div className="mt-3 pt-3 border-t border-slate-200 flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 overflow-x-auto pb-1 sm:pb-0">
                          {[
                            { key: 'all', label: 'All', count: allActivity.length },
                            { key: 'orders', label: 'Orders', count: allActivity.filter((e) => e.type === 'order').length },
                            { key: 'withdrawals', label: 'Withdrawals', count: allActivity.filter((e) => e.type === 'withdrawal').length },
                            { key: 'ledger', label: 'Ledger', count: allActivity.filter((e) => e.type === 'ledger').length },
                            { key: 'refunds', label: 'Refunds', count: allActivity.filter((e) => e.type === 'refund').length },
                          ].map((f) => (
                            <button
                              key={f.key}
                              type="button"
                              onClick={() => setActivityFilter(f.key)}
                              className={`px-2.5 py-1 text-xs font-bold rounded-lg transition-colors whitespace-nowrap flex items-center gap-1.5 ${activityFilter === f.key
                                ? 'bg-brand-600 text-white shadow-xs'
                                : 'bg-white border border-slate-200 text-slate-600 hover:bg-slate-100'
                                }`}
                            >
                              <span>{f.label}</span>
                              <span className={`text-[10px] px-1.5 py-0.2 rounded-full ${activityFilter === f.key ? 'bg-brand-700 text-white' : 'bg-slate-100 text-slate-500'
                                }`}>
                                {f.count}
                              </span>
                            </button>
                          ))}
                        </div>

                        <div className="relative min-w-[200px]">
                          <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2.5" />
                          <input
                            type="text"
                            placeholder="Search activity..."
                            value={activitySearch}
                            onChange={(e) => setActivitySearch(e.target.value)}
                            className="w-full text-xs pl-8 pr-3 py-1.5 border border-slate-200 rounded-lg focus:outline-none focus:ring-1 focus:ring-brand-500 bg-white"
                          />
                        </div>
                      </div>
                    </div>

                    {/* Activity Timeline List */}
                    {filteredActivity.length === 0 ? (
                      <div className="p-8 text-center bg-slate-50 rounded-xl border border-dashed border-slate-300">
                        <Activity className="w-8 h-8 text-slate-300 mx-auto mb-2" />
                        <p className="text-xs font-medium text-slate-600">No activity matching your criteria</p>
                        <p className="text-[11px] text-slate-400 mt-0.5">Try clearing the search or switching filters.</p>
                      </div>
                    ) : (
                      <div className="space-y-2.5">
                        {filteredActivity.map((evt) => (
                          <div
                            key={evt.id}
                            className="p-3 bg-white rounded-xl border border-slate-200 hover:border-slate-300 shadow-2xs transition-all"
                          >
                            <div className="flex items-start justify-between gap-3">
                              <div className="flex items-start gap-2.5">
                                <div className={`p-2 rounded-lg shrink-0 mt-0.5 ${evt.type === 'order'
                                  ? 'bg-indigo-50 text-indigo-600 border border-indigo-100'
                                  : evt.type === 'withdrawal'
                                    ? 'bg-amber-50 text-amber-600 border border-amber-100'
                                    : evt.type === 'refund'
                                      ? 'bg-rose-50 text-rose-600 border border-rose-100'
                                      : 'bg-emerald-50 text-emerald-600 border border-emerald-100'
                                  }`}>
                                  {evt.type === 'order' && <ShoppingCart className="w-4 h-4" />}
                                  {evt.type === 'withdrawal' && <CreditCard className="w-4 h-4" />}
                                  {evt.type === 'refund' && <RotateCcw className="w-4 h-4" />}
                                  {evt.type === 'ledger' && <Wallet className="w-4 h-4" />}
                                </div>

                                <div className="min-w-0">
                                  <div className="flex items-center gap-2 flex-wrap">
                                    <span className="text-xs font-bold text-slate-900 truncate">
                                      {evt.title}
                                    </span>
                                    <Badge
                                      variant={
                                        ['APPROVED', 'PAID', 'RECORDED'].includes(evt.status)
                                          ? 'success'
                                          : ['REJECTED', 'REFUNDED', 'BLOCKED'].includes(evt.status)
                                            ? 'danger'
                                            : 'warning'
                                      }
                                      size="sm"
                                    >
                                      {evt.status}
                                    </Badge>
                                    {(evt.productLabel || evt.itemType) && (
                                      <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-indigo-50 text-indigo-700 border border-indigo-200/70">
                                        {evt.productLabel || evt.itemType}
                                      </span>
                                    )}
                                  </div>

                                  <div className="flex items-center gap-2 mt-1 text-[11px] text-slate-500 flex-wrap">
                                    <span className="flex items-center gap-1 font-mono">
                                      <Clock className="w-3 h-3 text-slate-400" />
                                      {evt.timestamp ? new Date(evt.timestamp).toLocaleString() : 'N/A'}
                                    </span>
                                    {evt.account && (
                                      <span className="text-slate-600 font-mono">
                                        · Account: {evt.account}
                                      </span>
                                    )}
                                    {evt.txId && (
                                      <span className="text-slate-600 font-mono flex items-center gap-1">
                                        · ID: {evt.txId}
                                        <button
                                          type="button"
                                          onClick={() => handleCopy(evt.txId, evt.id)}
                                          className="hover:text-brand-600"
                                          title="Copy ID"
                                        >
                                          {copiedId === evt.id ? <Check className="w-3 h-3 text-emerald-600" /> : <Copy className="w-3 h-3" />}
                                        </button>
                                      </span>
                                    )}
                                  </div>

                                  {evt.rejectionReason && (
                                    <div className="mt-1 text-[11px] text-rose-600 bg-rose-50 border border-rose-100 px-2 py-0.5 rounded">
                                      Rejection Reason: {evt.rejectionReason}
                                    </div>
                                  )}
                                </div>
                              </div>

                              {/* Amount badge */}
                              <div className="text-right shrink-0">
                                <span className={`text-xs font-bold font-mono px-2 py-1 rounded-lg ${evt.isCredit
                                  ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                                  : 'bg-rose-50 text-rose-700 border border-rose-200'
                                  }`}>
                                  {evt.isCredit ? '+' : '-'}৳{formatBdtAmount(evt.amountBdt)} BDT
                                </span>
                                <span className="block text-[10px] text-slate-400 mt-1 uppercase font-semibold">
                                  {evt.type}
                                </span>
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}

                    {Array.isArray(profile?.historical_payout_methods) && profile.historical_payout_methods.length > 0 && (
                      <div className="space-y-2 pt-2">
                        <h4 className="text-[11px] font-bold text-slate-500 uppercase tracking-wider">
                          Historical Withdrawal Methods ({profile.historical_payout_methods.length})
                        </h4>
                        <div className="grid grid-cols-1 gap-2">
                          {profile.historical_payout_methods.map((hm, hIdx) => (
                            <div
                              key={`${hm.method}-${hm.account}-${hIdx}`}
                              className="p-3 bg-white rounded-xl border border-slate-200 flex justify-between items-center text-xs"
                            >
                              <div>
                                <div className="font-bold text-slate-800">{hm.method}</div>
                                <div className="font-mono text-slate-600 mt-0.5">{hm.account || 'N/A'}</div>
                              </div>
                              <Badge variant="neutral" size="sm">
                                {hm.payout_count || 1} payout{(hm.payout_count || 1) === 1 ? '' : 's'}
                              </Badge>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {/* TAB 2: PAYMENT METHODS */}
                {activeTab === 'payment_methods' && (
                  <div className="space-y-4">
                    {/* Privacy Policy Banner */}
                    <div className={`p-4 rounded-xl border flex items-start gap-3 ${isMaskedView
                      ? 'bg-amber-50/70 border-amber-200 text-amber-900'
                      : 'bg-emerald-50/70 border-emerald-200 text-emerald-900'
                      }`}>
                      {isMaskedView ? (
                        <ShieldAlert className="w-5 h-5 text-amber-600 shrink-0 mt-0.5" />
                      ) : (
                        <ShieldCheck className="w-5 h-5 text-emerald-600 shrink-0 mt-0.5" />
                      )}
                      <div className="text-xs">
                        <span className="font-bold block">
                          {isMaskedView
                            ? 'Role-Based Privacy Masking Enforced'
                            : 'Super Admin Unmasked Payment View'}
                        </span>
                        <p className="mt-0.5 text-slate-600">
                          {isMaskedView
                            ? 'Auditors and Support Agents see only masked PII account numbers. Account credentials cannot be revealed from this interface.'
                            : 'You are authenticated as Super Administrator. Authoritative raw payment destination data is presented for operational integrity.'}
                        </p>
                      </div>
                    </div>

                    {/* Method Cards */}
                    {Object.keys(paymentMethods).length === 0 && (!Array.isArray(profile?.historical_payout_methods) || profile.historical_payout_methods.length === 0) ? (
                      <div className="py-12 text-center text-xs text-slate-400 bg-slate-50 rounded-xl border border-dashed border-slate-200">
                        <CreditCard className="w-8 h-8 mx-auto text-slate-300 mb-2" />
                        No disbursement payment methods configured for this user.
                      </div>
                    ) : (
                      <div className="grid grid-cols-1 gap-3">
                        {/* bKash */}
                        {paymentMethods.bkash && (
                          <div className="p-4 bg-slate-50 rounded-xl border border-slate-200 flex justify-between items-center text-xs">
                            <div>
                              <div className="flex items-center gap-2">
                                <span className="font-bold text-pink-700">bKash</span>
                                <Badge variant="neutral" size="sm">
                                  {typeof paymentMethods.bkash === 'object' ? (paymentMethods.bkash.account_type || 'Personal') : 'Personal'}
                                </Badge>
                              </div>
                              <div className="font-mono text-sm font-bold text-slate-900 mt-1">
                                {typeof paymentMethods.bkash === 'string'
                                  ? paymentMethods.bkash
                                  : (paymentMethods.bkash?.account_number || paymentMethods.bkash?.number || 'N/A')}
                              </div>
                            </div>
                            <span className="text-[11px] text-slate-400">Mobile Financial</span>
                          </div>
                        )}

                        {/* Nagad */}
                        {paymentMethods.nagad && (
                          <div className="p-4 bg-slate-50 rounded-xl border border-slate-200 flex justify-between items-center text-xs">
                            <div>
                              <div className="flex items-center gap-2">
                                <span className="font-bold text-orange-700">Nagad</span>
                                <Badge variant="neutral" size="sm">
                                  {typeof paymentMethods.nagad === 'object' ? (paymentMethods.nagad.account_type || 'Personal') : 'Personal'}
                                </Badge>
                              </div>
                              <div className="font-mono text-sm font-bold text-slate-900 mt-1">
                                {typeof paymentMethods.nagad === 'string'
                                  ? paymentMethods.nagad
                                  : (paymentMethods.nagad?.account_number || paymentMethods.nagad?.number || 'N/A')}
                              </div>
                            </div>
                            <span className="text-[11px] text-slate-400">Mobile Financial</span>
                          </div>
                        )}

                        {/* Rocket */}
                        {paymentMethods.rocket && (
                          <div className="p-4 bg-slate-50 rounded-xl border border-slate-200 flex justify-between items-center text-xs">
                            <div>
                              <div className="flex items-center gap-2">
                                <span className="font-bold text-purple-700">Rocket</span>
                                <Badge variant="neutral" size="sm">
                                  {typeof paymentMethods.rocket === 'object' ? (paymentMethods.rocket.account_type || 'Personal') : 'Personal'}
                                </Badge>
                              </div>
                              <div className="font-mono text-sm font-bold text-slate-900 mt-1">
                                {typeof paymentMethods.rocket === 'string'
                                  ? paymentMethods.rocket
                                  : (paymentMethods.rocket?.account_number || paymentMethods.rocket?.number || 'N/A')}
                              </div>
                            </div>
                            <span className="text-[11px] text-slate-400">Mobile Financial (DBBL)</span>
                          </div>
                        )}

                        {/* Upay */}
                        {paymentMethods.upay && (
                          <div className="p-4 bg-slate-50 rounded-xl border border-slate-200 flex justify-between items-center text-xs">
                            <div>
                              <div className="flex items-center gap-2">
                                <span className="font-bold text-sky-700">Upay</span>
                                <Badge variant="neutral" size="sm">
                                  {typeof paymentMethods.upay === 'object' ? (paymentMethods.upay.account_type || 'Personal') : 'Personal'}
                                </Badge>
                              </div>
                              <div className="font-mono text-sm font-bold text-slate-900 mt-1">
                                {typeof paymentMethods.upay === 'string'
                                  ? paymentMethods.upay
                                  : (paymentMethods.upay?.account_number || paymentMethods.upay?.number || 'N/A')}
                              </div>
                            </div>
                            <span className="text-[11px] text-slate-400">Mobile Financial</span>
                          </div>
                        )}

                        {/* Cellfin */}
                        {paymentMethods.cellfin && (
                          <div className="p-4 bg-slate-50 rounded-xl border border-slate-200 flex justify-between items-center text-xs">
                            <div>
                              <div className="flex items-center gap-2">
                                <span className="font-bold text-emerald-700">Cellfin</span>
                                <Badge variant="neutral" size="sm">IBBL</Badge>
                              </div>
                              <div className="font-mono text-sm font-bold text-slate-900 mt-1">
                                {typeof paymentMethods.cellfin === 'string'
                                  ? paymentMethods.cellfin
                                  : (paymentMethods.cellfin?.account_number || paymentMethods.cellfin?.number || paymentMethods.cellfin_mobile_number || 'N/A')}
                              </div>
                            </div>
                            <span className="text-[11px] text-slate-400">Digital Banking</span>
                          </div>
                        )}

                        {/* Bank Account */}
                        {(paymentMethods.bank || paymentMethods.bank_account_number) && (
                          <div className="p-4 bg-slate-50 rounded-xl border border-slate-200 text-xs space-y-1">
                            <div className="flex items-center justify-between">
                              <span className="font-bold text-indigo-700">Commercial Bank Transfer</span>
                              <span className="text-[11px] text-slate-400">EFTN / NPSB</span>
                            </div>
                            <div className="font-mono text-sm font-bold text-slate-900">
                              {typeof paymentMethods.bank === 'string'
                                ? paymentMethods.bank
                                : (paymentMethods.bank?.account_number || paymentMethods.bank_account_number || 'N/A')}
                            </div>
                            <div className="text-slate-600 flex gap-3 text-[11px]">
                              <span>Bank: <b>{paymentMethods.bank?.bank_name || paymentMethods.bank_name || 'N/A'}</b></span>
                              <span>Holder: <b>{paymentMethods.bank?.account_holder || paymentMethods.bank_account_holder || 'N/A'}</b></span>
                            </div>
                          </div>
                        )}

                        {/* Binance Pay */}
                        {(paymentMethods.binance || paymentMethods.binance_uid) && (
                          <div className="p-4 bg-slate-50 rounded-xl border border-slate-200 flex justify-between items-center text-xs">
                            <div>
                              <div className="flex items-center gap-2">
                                <span className="font-bold text-yellow-700">Binance Pay</span>
                                <Badge variant="neutral" size="sm">Crypto</Badge>
                              </div>
                              <div className="flex items-center gap-2 mt-1">
                                <span className="font-mono text-sm font-bold text-slate-900">
                                  {typeof paymentMethods.binance === 'string'
                                    ? paymentMethods.binance
                                    : (paymentMethods.binance?.binance_id || paymentMethods.binance?.pay_id || paymentMethods.binance_uid || 'N/A')}
                                </span>
                                <button
                                  type="button"
                                  onClick={() => {
                                    const bVal = typeof paymentMethods.binance === 'string'
                                      ? paymentMethods.binance
                                      : (paymentMethods.binance?.binance_id || paymentMethods.binance?.pay_id || paymentMethods.binance_uid || '');
                                    handleCopy(bVal, 'binance-uid');
                                  }}
                                  className="p-1 text-slate-400 hover:text-slate-700 rounded transition-colors"
                                  title="Copy Binance UID"
                                  aria-label="Copy Binance UID"
                                >
                                  {copiedId === 'binance-uid' ? (
                                    <Check className="w-3.5 h-3.5 text-emerald-600" />
                                  ) : (
                                    <Copy className="w-3.5 h-3.5" />
                                  )}
                                </button>
                              </div>
                            </div>
                            <span className="text-[11px] text-slate-400">USDT / Web3</span>
                          </div>
                        )}
                      </div>
                    )}

                    {Array.isArray(profile?.historical_payout_methods) && profile.historical_payout_methods.length > 0 && (
                      <div className="space-y-2 pt-2">
                        <h4 className="text-[11px] font-bold text-slate-500 uppercase tracking-wider">
                          Historical Withdrawal Methods ({profile.historical_payout_methods.length})
                        </h4>
                        <div className="grid grid-cols-1 gap-2">
                          {profile.historical_payout_methods.map((hm, hIdx) => (
                            <div
                              key={`${hm.method}-${hm.account}-${hIdx}`}
                              className="p-3 bg-white rounded-xl border border-slate-200 flex justify-between items-center text-xs"
                            >
                              <div>
                                <div className="font-bold text-slate-800">{hm.method}</div>
                                <div className="font-mono text-slate-600 mt-0.5">{hm.account || 'N/A'}</div>
                              </div>
                              <Badge variant="neutral" size="sm">
                                {hm.payout_count || 1} payout{(hm.payout_count || 1) === 1 ? '' : 's'}
                              </Badge>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {/* TAB 3: ORDERS */}
                {activeTab === 'orders' && (
                  <div className="space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h3 className="text-xs font-bold text-slate-500 uppercase tracking-wider">
                        Submitted Play Orders ({ordersList.length})
                      </h3>
                      <div className="flex items-center gap-1.5">
                        {[
                          { key: 'ALL', label: 'All' },
                          { key: 'GPC', label: 'GPC' },
                          { key: 'COUPON', label: 'Coupon' },
                        ].map((pill) => (
                          <button
                            key={pill.key}
                            type="button"
                            onClick={() => setOrderTypeFilter(pill.key)}
                            className={`px-2.5 py-1 rounded-lg text-[11px] font-semibold border transition-all ${orderTypeFilter === pill.key
                              ? 'bg-brand-600 text-white border-brand-600 shadow-xs'
                              : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-50'
                              }`}
                          >
                            {pill.label}
                          </button>
                        ))}
                      </div>
                    </div>

                    {ordersList.length === 0 ? (
                      <div className="py-12 text-center text-xs text-slate-400 bg-slate-50 rounded-xl border border-dashed border-slate-200">
                        <ShoppingCart className="w-8 h-8 mx-auto text-slate-300 mb-2" />
                        No orders recorded for this user account.
                      </div>
                    ) : (
                      <div className="space-y-2">
                        {ordersList
                          .filter((ord) => {
                            if (orderTypeFilter === 'ALL') return true;
                            const lbl = getOrderProductLabel(ord).toUpperCase();
                            return orderTypeFilter === 'COUPON' ? lbl === 'COUPON' : lbl === 'GPC';
                          })
                          .map((ord, idx) => {
                            const qtyVal = getOrderUnits(ord);
                            const prodLabel = getOrderProductLabel(ord);
                            const rewardVal = (() => {
                              const bdtCands = [ord.reward_amount_bdt, ord.reward_bdt, ord.payout_bdt, ord.bdt_amount, ord.amount_bdt];
                              for (const v of bdtCands) {
                                if (v !== null && v !== undefined && Number(v) !== 0 && !Number.isNaN(Number(v))) return Number(v);
                              }
                              const minCands = [ord.reward_amount_minor, ord.reward_amount_paisa, ord.reward_minor, ord.reward_paisa, ord.amount_minor, ord.amount_paisa];
                              for (const m of minCands) {
                                if (m !== null && m !== undefined && Number(m) !== 0 && !Number.isNaN(Number(m))) return Number(m) / 100;
                              }
                              return 0;
                            })();
                            return (
                              <div
                                key={ord.order_code || ord.order_id || `user-ord-${idx}`}
                                className="p-3 bg-slate-50 rounded-xl border border-slate-200 text-xs flex flex-col sm:flex-row justify-between sm:items-center gap-2"
                              >
                                <div className="space-y-0.5">
                                  <div className="flex items-center gap-2 flex-wrap">
                                    <span className="font-mono font-bold text-slate-900">
                                      {ord.order_code || ord.order_id}
                                    </span>
                                    {renderStatusBadge(ord.status)}
                                    <span className="text-[11px] font-bold px-2 py-0.5 rounded bg-indigo-50 text-indigo-700 border border-indigo-200/70">
                                      {formatOrderUnits(qtyVal)} {prodLabel}
                                    </span>
                                  </div>
                                  <div className="text-[11px] text-slate-500 flex gap-2">
                                    <span>Google Play Order</span>
                                    {ord.created_at && (
                                      <span>• {ord.created_at.split('T')[0]}</span>
                                    )}
                                  </div>
                                </div>
                                <div className="flex items-center gap-4 text-right">
                                  <div>
                                    <span className="text-[10px] text-slate-400 block">Reward</span>
                                    <span className="font-bold font-mono text-emerald-700">
                                      +৳{formatBdtAmount(rewardVal)} BDT
                                    </span>
                                  </div>
                                </div>
                              </div>
                            );
                          })}
                      </div>
                    )}

                    {Array.isArray(profile?.historical_payout_methods) && profile.historical_payout_methods.length > 0 && (
                      <div className="space-y-2 pt-2">
                        <h4 className="text-[11px] font-bold text-slate-500 uppercase tracking-wider">
                          Historical Withdrawal Methods ({profile.historical_payout_methods.length})
                        </h4>
                        <div className="grid grid-cols-1 gap-2">
                          {profile.historical_payout_methods.map((hm, hIdx) => (
                            <div
                              key={`${hm.method}-${hm.account}-${hIdx}`}
                              className="p-3 bg-white rounded-xl border border-slate-200 flex justify-between items-center text-xs"
                            >
                              <div>
                                <div className="font-bold text-slate-800">{hm.method}</div>
                                <div className="font-mono text-slate-600 mt-0.5">{hm.account || 'N/A'}</div>
                              </div>
                              <Badge variant="neutral" size="sm">
                                {hm.payout_count || 1} payout{(hm.payout_count || 1) === 1 ? '' : 's'}
                              </Badge>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {/* TAB 4: FINANCIAL ACTIVITY */}
                {activeTab === 'financial' && (
                  <div className="space-y-4">
                    {/* Sub-tab selection */}
                    <div className="flex items-center justify-between border-b border-slate-200 pb-2">
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => setFinancialSubTab('withdrawals')}
                          className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors flex items-center gap-1.5 ${financialSubTab === 'withdrawals'
                            ? 'bg-slate-900 text-white'
                            : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                            }`}
                        >
                          <Wallet className="w-3.5 h-3.5" />
                          <span>Withdrawals ({withdrawalsList.length})</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => setFinancialSubTab('ledger')}
                          className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors flex items-center gap-1.5 ${financialSubTab === 'ledger'
                            ? 'bg-slate-900 text-white'
                            : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                            }`}
                        >
                          <FileText className="w-3.5 h-3.5" />
                          <span>Double-Entry Ledger ({transactionsList.length})</span>
                        </button>
                      </div>
                    </div>

                    {financialSubTab === 'withdrawals' ? (
                      <>
                        <h3 className="text-xs font-bold text-slate-500 uppercase tracking-wider">
                          Withdrawal Disbursals ({withdrawalsList.length})
                        </h3>

                        {withdrawalsList.length === 0 ? (
                          <div className="py-12 text-center text-xs text-slate-400 bg-slate-50 rounded-xl border border-dashed border-slate-200">
                            <Wallet className="w-8 h-8 mx-auto text-slate-300 mb-2" />
                            No payout records found for this account.
                          </div>
                        ) : (
                          <div className="space-y-2">
                            {withdrawalsList.map((wth, idx) => {
                              const wthBdt = typeof wth.amount_bdt === 'number'
                                ? wth.amount_bdt
                                : (wth.amount_minor || 0) / 100;
                              return (
                                <div
                                  key={wth.payout_code || wth.id || `user-wth-${idx}`}
                                  className="p-3 bg-slate-50 rounded-xl border border-slate-200 text-xs flex justify-between items-center"
                                >
                                  <div>
                                    <div className="flex items-center gap-2">
                                      <span className="font-mono font-bold text-slate-900">
                                        {wth.payout_code}
                                      </span>
                                      <Badge
                                        variant={
                                          wth.status === 'PAID'
                                            ? 'success'
                                            : wth.status === 'REJECTED'
                                              ? 'danger'
                                              : 'warning'
                                        }
                                        size="sm"
                                      >
                                        {wth.status}
                                      </Badge>
                                    </div>
                                    <div className="text-[11px] text-slate-500 mt-0.5">
                                      Method: <b>{wth.method}</b> ({wth.account_number || 'Masked'})
                                    </div>
                                  </div>
                                  <div className="text-right">
                                    <span className="font-bold text-slate-900 text-sm">
                                      ৳{wthBdt.toFixed(2)} BDT
                                    </span>
                                    {wth.created_at && (
                                      <span className="text-[10px] text-slate-400 block">
                                        {wth.created_at.split('T')[0]}
                                      </span>
                                    )}
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </>
                    ) : (
                      <>
                        <h3 className="text-xs font-bold text-slate-500 uppercase tracking-wider">
                          Authoritative Ledger Audit Trail ({transactionsList.length})
                        </h3>

                        {transactionsList.length === 0 ? (
                          <div className="py-12 text-center text-xs text-slate-400 bg-slate-50 rounded-xl border border-dashed border-slate-200">
                            <FileText className="w-8 h-8 mx-auto text-slate-300 mb-2" />
                            No double-entry ledger transactions recorded for this user.
                          </div>
                        ) : (
                          <div className="space-y-2">
                            {transactionsList.map((tx, idx) => {
                              const isCredit = ['CREDIT', 'REWARD', 'REWARD_EARNED', 'BONUS', 'ADJUSTMENT_CREDIT'].includes(String(tx.type || tx.entry_type || '').toUpperCase()) || ((tx.amount_paisa || 0) > 0 && !String(tx.type || '').toUpperCase().includes('DEBIT') && !String(tx.type || '').toUpperCase().includes('WITHDRAWAL') && !String(tx.type || '').toUpperCase().includes('PAYOUT'));
                              const txBdt = typeof tx.amount_bdt === 'number'
                                ? Math.abs(tx.amount_bdt)
                                : Math.abs(tx.amount_paisa || tx.amount || 0) / 100;
                              const balBdt = typeof tx.balance_after_bdt === 'number'
                                ? tx.balance_after_bdt
                                : (tx.balance_after_paisa != null ? tx.balance_after_paisa / 100 : null);
                              const entryId = tx.entry_code || tx.entry_id || tx.transaction_id || tx.reference_id || tx.id || `tx-${idx}`;

                              return (
                                <div
                                  key={entryId}
                                  className="p-3 bg-slate-50 rounded-xl border border-slate-200 text-xs flex flex-col sm:flex-row justify-between sm:items-center gap-2"
                                >
                                  <div className="space-y-0.5">
                                    <div className="flex items-center gap-2">
                                      <span className="font-mono font-bold text-slate-900">
                                        {entryId}
                                      </span>
                                      <button
                                        type="button"
                                        onClick={() => handleCopy(entryId, entryId)}
                                        className="text-slate-400 hover:text-slate-600 p-0.5"
                                        title="Copy Transaction ID"
                                      >
                                        {copiedId === entryId ? <Check className="w-3 h-3 text-emerald-600" /> : <Copy className="w-3 h-3" />}
                                      </button>
                                      <Badge
                                        variant={isCredit ? 'success' : 'neutral'}
                                        size="sm"
                                      >
                                        {tx.type || tx.entry_type || 'LEDGER'}
                                      </Badge>
                                    </div>
                                    <div className="text-[11px] text-slate-600">
                                      {tx.description || tx.reason || 'Ledger transaction'}
                                      {tx.reference_id && (
                                        <span className="font-mono ml-1 text-slate-400">
                                          (ref: {tx.reference_id})
                                        </span>
                                      )}
                                    </div>
                                    {tx.created_at && (
                                      <div className="text-[10px] text-slate-400">
                                        {tx.created_at.slice(0, 19).replace('T', ' ')}
                                      </div>
                                    )}
                                  </div>
                                  <div className="text-right">
                                    <div className={`font-mono font-bold text-sm ${isCredit ? 'text-emerald-700' : 'text-rose-700'}`}>
                                      {isCredit ? '+' : '-'}৳{txBdt.toFixed(2)} BDT
                                    </div>
                                    {balBdt != null && (
                                      <div className="text-[10px] text-slate-400 font-mono">
                                        Balance: ৳{balBdt.toFixed(2)}
                                      </div>
                                    )}
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </>
                    )}
                  </div>
                )}

                {/* TAB 5: ADMIN NOTES */}
                {activeTab === 'notes' && (
                  <div className="space-y-5">
                    {/* Add Note Form (Super Admin & Support Agent Only) */}
                    {canManageNotes ? (
                      <form onSubmit={handleAddNote} className="bg-slate-50 p-4 rounded-xl border border-slate-200 space-y-3">
                        <h4 className="text-xs font-bold text-slate-800 flex items-center gap-1.5">
                          <MessageSquare className="w-3.5 h-3.5 text-brand-600" />
                          Record Internal Administrative Note
                        </h4>

                        {noteError && (
                          <AlertBanner
                            variant="error"
                            title="Note Error"
                            message={noteError}
                            onDismiss={() => setNoteError(null)}
                          />
                        )}

                        <div className="flex gap-2">
                          <select
                            value={noteCategory}
                            onChange={(e) => setNoteCategory(e.target.value)}
                            className="text-xs rounded-lg border border-slate-200 bg-white p-2 font-medium text-slate-800 focus:ring-1 focus:ring-brand-500 outline-none"
                          >
                            {NOTE_CATEGORIES.map((cat) => (
                              <option key={cat.value} value={cat.value}>
                                {cat.label}
                              </option>
                            ))}
                          </select>
                        </div>

                        <textarea
                          rows={3}
                          placeholder="Type internal case note, risk assessment, or customer communication details..."
                          value={noteContent}
                          onChange={(e) => setNoteContent(e.target.value)}
                          maxLength={2000}
                          className="w-full text-xs rounded-xl border border-slate-200 p-2.5 focus:ring-2 focus:ring-brand-500 outline-none bg-white"
                        />

                        <div className="flex items-center justify-between text-[11px] text-slate-400">
                          <span>{noteContent.length} / 2,000 characters</span>
                          <Button
                            size="sm"
                            type="submit"
                            variant="primary"
                            isLoading={noteSubmitting}
                            disabled={!noteContent.trim() || noteSubmitting}
                          >
                            Save Audit Note
                          </Button>
                        </div>
                      </form>
                    ) : (
                      <div className="p-3 bg-amber-50 rounded-xl border border-amber-200 text-xs text-amber-800 flex items-center gap-2">
                        <Lock className="w-4 h-4 shrink-0" />
                        Auditor standing is read-only. Note creation is restricted to Support Agents and Super Administrators.
                      </div>
                    )}

                    {/* Notes List */}
                    <div className="space-y-3">
                      <h4 className="text-xs font-bold text-slate-500 uppercase tracking-wider">
                        Audit Trail Notes ({notes.length})
                      </h4>

                      {notesLoading ? (
                        <div className="py-8 flex justify-center">
                          <LoadingSpinner size="sm" text="Loading notes..." />
                        </div>
                      ) : notes.length === 0 ? (
                        <div className="py-10 text-center text-xs text-slate-400 bg-slate-50 rounded-xl border border-dashed border-slate-200">
                          <StickyNote className="w-8 h-8 mx-auto text-slate-300 mb-2" />
                          No administrative notes recorded for this user profile.
                        </div>
                      ) : (
                        notes.map((note, idx) => (
                          <div
                            key={note.note_id || note.id || `user-note-${idx}`}
                            className="p-3.5 bg-slate-50 rounded-xl border border-slate-200 text-xs space-y-2"
                          >
                            <div className="flex items-center justify-between">
                              <div className="flex items-center gap-2">
                                <Badge
                                  variant={
                                    note.category === 'RISK_ALERT'
                                      ? 'danger'
                                      : note.category === 'DISPUTE'
                                        ? 'warning'
                                        : 'neutral'
                                  }
                                  size="sm"
                                >
                                  {note.category || 'GENERAL'}
                                </Badge>
                                <span className="font-semibold text-slate-700">
                                  {note.created_by || 'Admin'}
                                </span>
                              </div>
                              <span className="text-[11px] text-slate-400">
                                {note.created_at ? note.created_at.replace('T', ' ').split('.')[0] : ''}
                              </span>
                            </div>
                            <p className="text-slate-800 whitespace-pre-wrap leading-relaxed">
                              {note.note}
                            </p>
                          </div>
                        ))
                      )}
                    </div>
                  </div>
                )}

                {/* TAB 6: DISPUTES */}
                {activeTab === 'disputes' && (
                  <div className="space-y-4">
                    <h3 className="text-xs font-bold text-slate-500 uppercase tracking-wider">
                      Dispute Cases & Claims ({disputes.length})
                    </h3>

                    {disputesLoading ? (
                      <div className="py-8 flex justify-center">
                        <LoadingSpinner size="sm" text="Loading dispute records..." />
                      </div>
                    ) : disputes.length === 0 ? (
                      <div className="py-12 text-center text-xs text-slate-400 bg-slate-50 rounded-xl border border-dashed border-slate-200">
                        <CheckCircle2 className="w-8 h-8 mx-auto text-emerald-400 mb-2" />
                        No active disputes or claims on this user account.
                      </div>
                    ) : (
                      <div className="space-y-3">
                        {disputes.map((disp, idx) => (
                          <div
                            key={disp.dispute_id || disp.dispute_code || disp.id || `user-disp-${idx}`}
                            className="p-4 bg-slate-50 rounded-xl border border-slate-200 text-xs space-y-2"
                          >
                            <div className="flex items-center justify-between">
                              <div className="flex items-center gap-2">
                                <span className="font-mono font-bold text-slate-900">
                                  {disp.dispute_code || disp.dispute_id}
                                </span>
                                <Badge
                                  variant={
                                    disp.status === 'RESOLVED'
                                      ? 'success'
                                      : disp.status === 'REJECTED'
                                        ? 'danger'
                                        : 'warning'
                                  }
                                  size="sm"
                                >
                                  {disp.status}
                                </Badge>
                              </div>
                              <span className="text-[11px] text-slate-400">
                                {disp.created_at ? disp.created_at.split('T')[0] : ''}
                              </span>
                            </div>

                            <div className="text-slate-700">
                              <span className="font-medium text-slate-500 block text-[11px]">Reason</span>
                              {disp.reason}
                            </div>

                            {disp.resolution_note && (
                              <div className="p-2.5 bg-emerald-50/70 border border-emerald-200 rounded-lg text-emerald-900 text-[11px]">
                                <span className="font-bold block">Resolution Details:</span>
                                {disp.resolution_note}
                              </div>
                            )}

                            {canResolveDisputes && disp.status !== 'RESOLVED' && disp.status !== 'REJECTED' && (
                              <div className="pt-2 flex justify-end">
                                <Button
                                  size="sm"
                                  variant="outline"
                                  onClick={() => {
                                    setSelectedDispute(disp);
                                    setDisputeTargetStatus('RESOLVED');
                                    setDisputeResolutionNote('');
                                  }}
                                >
                                  Update / Resolve Dispute
                                </Button>
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    )}

                    {Array.isArray(profile?.historical_payout_methods) && profile.historical_payout_methods.length > 0 && (
                      <div className="space-y-2 pt-2">
                        <h4 className="text-[11px] font-bold text-slate-500 uppercase tracking-wider">
                          Historical Withdrawal Methods ({profile.historical_payout_methods.length})
                        </h4>
                        <div className="grid grid-cols-1 gap-2">
                          {profile.historical_payout_methods.map((hm, hIdx) => (
                            <div
                              key={`${hm.method}-${hm.account}-${hIdx}`}
                              className="p-3 bg-white rounded-xl border border-slate-200 flex justify-between items-center text-xs"
                            >
                              <div>
                                <div className="font-bold text-slate-800">{hm.method}</div>
                                <div className="font-mono text-slate-600 mt-0.5">{hm.account || 'N/A'}</div>
                              </div>
                              <Badge variant="neutral" size="sm">
                                {hm.payout_count || 1} payout{(hm.payout_count || 1) === 1 ? '' : 's'}
                              </Badge>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {/* TAB 7: MANAGEMENT ACTIONS */}
                {activeTab === 'actions' && (
                  <div className="space-y-6">
                    {/* Read-Only Notice for Auditor */}
                    {isAuditor && (
                      <div className="p-4 bg-amber-50 border border-amber-200 rounded-xl text-xs text-amber-900 flex items-start gap-3">
                        <Lock className="w-5 h-5 text-amber-600 shrink-0 mt-0.5" />
                        <div>
                          <span className="font-bold block">Auditor Read-Only Mode</span>
                          <p className="mt-0.5 text-slate-600">
                            Your account is assigned the Auditor role. Standing changes, balance adjustments, and dispute mutations are disabled.
                          </p>
                        </div>
                      </div>
                    )}

                    {/* Section A: User Standing Management (Super Admin ONLY!) */}
                    <div className="p-4 bg-slate-50 rounded-xl border border-slate-200 space-y-4">
                      <div className="flex items-center justify-between">
                        <div>
                          <h4 className="text-xs font-bold text-slate-900 flex items-center gap-1.5">
                            <Shield className="w-4 h-4 text-brand-600" />
                            Account Standing & Access Control
                          </h4>
                          <p className="text-[11px] text-slate-500 mt-0.5">
                            Modify user standing to ACTIVE, SUSPENDED, or BLOCKED. Every state change is immutably logged.
                          </p>
                        </div>
                        {renderStatusBadge(profile.status || profile.account_status)}
                      </div>

                      {canModifyStatus ? (
                        <div className="space-y-3 pt-2 border-t border-slate-200">
                          <div>
                            <label className="block text-xs font-semibold text-slate-700 mb-1">
                              New Target Standing
                            </label>
                            <select
                              value={targetStatus}
                              onChange={(e) => setTargetStatus(e.target.value)}
                              className="w-full text-xs rounded-xl border border-slate-200 p-2.5 bg-white text-slate-800 font-medium focus:ring-2 focus:ring-brand-500 outline-none"
                            >
                              <option value="ACTIVE">ACTIVE (Full access to submissions and withdrawals)</option>
                              <option value="SUSPENDED">SUSPENDED (Temporary restriction pending verification)</option>
                              <option value="BLOCKED">BLOCKED (Permanent ban; all submissions rejected)</option>
                            </select>
                          </div>

                          <div>
                            <label className="block text-xs font-semibold text-slate-700 mb-1">
                              Audit Justification Reason <span className="text-rose-500">*</span>
                            </label>
                            <textarea
                              rows={2}
                              placeholder="Required administrative reason for standing mutation (audited)..."
                              value={statusReason}
                              onChange={(e) => setStatusReason(e.target.value)}
                              className="w-full text-xs rounded-xl border border-slate-200 p-2.5 bg-white focus:ring-2 focus:ring-brand-500 outline-none"
                            />
                          </div>

                          <div className="flex justify-end pt-2">
                            <Button
                              size="sm"
                              variant={targetStatus === 'BLOCKED' ? 'danger' : 'primary'}
                              disabled={!statusReason.trim()}
                              onClick={() => {
                                setStatusError(null);
                                setStatusConfirmOpen(true);
                              }}
                            >
                              Apply Standing Change
                            </Button>
                          </div>
                        </div>
                      ) : (
                        <div className="p-3 bg-amber-50/70 border border-amber-200 rounded-xl text-xs text-amber-900 flex items-center gap-2">
                          <Lock className="w-4 h-4 shrink-0 text-amber-600" />
                          <span>
                            <b>Privilege Restricted:</b> User account standing modification requires Super Administrator privileges. Support Agents and Auditors cannot mutate account status.
                          </span>
                        </div>
                      )}
                    </div>

                    {/* Section B: Financial Balance Adjustment (Super Admin ONLY!) */}
                    <div className="p-4 bg-slate-50 rounded-xl border border-slate-200 space-y-4">
                      <div>
                        <div className="flex items-center justify-between">
                          <h4 className="text-xs font-bold text-slate-900 flex items-center gap-1.5">
                            <DollarSign className="w-4 h-4 text-emerald-600" />
                            Double-Entry Ledger Balance Adjustment
                          </h4>
                          <span className="text-xs font-bold text-slate-800">
                            Current: ৳{availBdt.toFixed(2)} BDT
                          </span>
                        </div>
                        <p className="text-[11px] text-slate-500 mt-0.5">
                          Directly mutates available vault balances with authoritative double-entry ledger bookkeeping.
                        </p>
                      </div>

                      {canAdjustBalance ? (
                        <div className="space-y-3 pt-2 border-t border-slate-200">
                          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                            <div>
                              <label className="block text-xs font-semibold text-slate-700 mb-1">
                                Adjustment Direction
                              </label>
                              <div className="grid grid-cols-2 gap-2">
                                <button
                                  type="button"
                                  onClick={() => setAdjustmentDirection('CREDIT')}
                                  className={`p-2 rounded-xl text-xs font-bold border transition-colors flex items-center justify-center gap-1 ${adjustmentDirection === 'CREDIT'
                                    ? 'bg-emerald-50 border-emerald-300 text-emerald-700'
                                    : 'bg-white border-slate-200 text-slate-600'
                                    }`}
                                >
                                  <ArrowDownLeft className="w-3.5 h-3.5" />
                                  CREDIT (+)
                                </button>
                                <button
                                  type="button"
                                  onClick={() => setAdjustmentDirection('DEBIT')}
                                  className={`p-2 rounded-xl text-xs font-bold border transition-colors flex items-center justify-center gap-1 ${adjustmentDirection === 'DEBIT'
                                    ? 'bg-rose-50 border-rose-300 text-rose-700'
                                    : 'bg-white border-slate-200 text-slate-600'
                                    }`}
                                >
                                  <ArrowUpRight className="w-3.5 h-3.5" />
                                  DEBIT (-)
                                </button>
                              </div>
                            </div>

                            <div>
                              <label className="block text-xs font-semibold text-slate-700 mb-1">
                                Amount in BDT <span className="text-rose-500">*</span>
                              </label>
                              <Input
                                type="number"
                                step="0.01"
                                min="0.01"
                                placeholder="e.g. 500.00"
                                value={adjustmentBdt}
                                onChange={(e) => setAdjustmentBdt(e.target.value)}
                              />
                              {adjustmentBdt && !isNaN(parseFloat(adjustmentBdt)) && (
                                <span className="text-[10px] text-slate-400 font-mono mt-1 block">
                                  = {Math.round(parseFloat(adjustmentBdt) * 100)} integer paisa
                                </span>
                              )}
                            </div>
                          </div>

                          <div>
                            <label className="block text-xs font-semibold text-slate-700 mb-1">
                              Audit Reason / Note (Sent to User via Telegram) <span className="text-rose-500">*</span>
                            </label>
                            <textarea
                              rows={2}
                              required
                              placeholder="Required note delivered to user via Telegram (e.g. Manual reward credit for ticket #4912)..."
                              value={adjustmentReason}
                              onChange={(e) => setAdjustmentReason(e.target.value)}
                              className="w-full text-xs rounded-xl border border-slate-200 p-2.5 bg-white focus:ring-2 focus:ring-brand-500 outline-none"
                            />
                            {!adjustmentReason.trim() && (
                              <p className="text-[11px] text-rose-600 mt-1">
                                An audit reason / note is required before confirming this balance adjustment.
                              </p>
                            )}
                          </div>

                          <div>
                            <label className="block text-xs font-semibold text-slate-700 mb-1">
                              Reference ID / Ticket (Optional)
                            </label>
                            <Input
                              placeholder="e.g. TICKET-9921 or ORDER-XYZ"
                              value={adjustmentReference}
                              onChange={(e) => setAdjustmentReference(e.target.value)}
                            />
                          </div>

                          <div className="flex justify-end pt-2">
                            <Button
                              size="sm"
                              variant="primary"
                              disabled={!adjustmentBdt || !adjustmentReason.trim()}
                              onClick={() => {
                                setBalanceError(null);
                                setBalanceConfirmOpen(true);
                              }}
                            >
                              Review & Adjust Balance
                            </Button>
                          </div>
                        </div>
                      ) : (
                        <div className="p-3 bg-amber-50/70 border border-amber-200 rounded-xl text-xs text-amber-900 flex items-center gap-2">
                          <Lock className="w-4 h-4 shrink-0 text-amber-600" />
                          <span>
                            <b>Privilege Restricted:</b> Direct financial balance adjustment requires Super Administrator role. Support Agents cannot modify ledger accounts.
                          </span>
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      </div>

      {/* Confirmation Modal: Account Standing */}
      {statusConfirmOpen && (
        <Modal
          isOpen={true}
          onClose={() => setStatusConfirmOpen(false)}
          title="Confirm Standing Mutation"
          maxWidth="max-w-md"
        >
          <div className="space-y-4">
            {statusError && (
              <AlertBanner
                variant="error"
                title="Mutation Error"
                message={statusError}
                onDismiss={() => setStatusError(null)}
              />
            )}

            <div className="p-3 bg-slate-50 rounded-xl border border-slate-200 text-xs space-y-2">
              <div className="flex justify-between">
                <span className="text-slate-500">Target User:</span>
                <span className="font-mono font-bold text-slate-800">{canonicalUserId || 'N/A'}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-500">Current Standing:</span>
                <span className="font-bold text-slate-800">{profile?.status || 'ACTIVE'}</span>
              </div>
              <div className="flex justify-between items-center">
                <span className="text-slate-500">New Standing:</span>
                {renderStatusBadge(targetStatus)}
              </div>
              <div className="pt-2 border-t border-slate-200">
                <span className="text-slate-500 block text-[11px]">Audit Reason:</span>
                <p className="font-medium text-slate-800 italic">{statusReason}</p>
              </div>
            </div>

            {targetStatus === 'BLOCKED' && (
              <div className="p-3 bg-rose-50 border border-rose-200 rounded-xl text-rose-800 text-xs flex gap-2">
                <AlertTriangle className="w-4 h-4 text-rose-600 shrink-0 mt-0.5" />
                <span>
                  <b>Caution:</b> Blocking a user permanently denies bot operations and rejects order claims.
                </span>
              </div>
            )}

            <div className="flex justify-end gap-2 pt-2 border-t border-slate-100">
              <Button
                size="sm"
                variant="outline"
                onClick={() => setStatusConfirmOpen(false)}
                disabled={statusSubmitting}
              >
                Cancel
              </Button>
              <Button
                size="sm"
                variant={targetStatus === 'BLOCKED' ? 'danger' : 'primary'}
                isLoading={statusSubmitting}
                onClick={handleExecuteStatusChange}
              >
                Confirm Standing Update
              </Button>
            </div>
          </div>
        </Modal>
      )}

      {/* Confirmation Modal: Balance Adjustment */}
      {balanceConfirmOpen && (
        <Modal
          isOpen={true}
          onClose={() => setBalanceConfirmOpen(false)}
          title="Authoritative Balance Adjustment"
          maxWidth="max-w-md"
        >
          <div className="space-y-4">
            {balanceError && (
              <AlertBanner
                variant="error"
                title="Adjustment Error"
                message={balanceError}
                onDismiss={() => setBalanceError(null)}
              />
            )}

            <div className="p-3 bg-slate-50 rounded-xl border border-slate-200 text-xs space-y-2">
              <div className="flex justify-between">
                <span className="text-slate-500">User ID:</span>
                <span className="font-mono font-bold text-slate-800">
                  {resolvedAdjustTargetId || canonicalUserId || 'N/A'}
                  {profile?.username ? ` (@${String(profile.username).replace(/^@/, '')})` : ''}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-500">Current Balance:</span>
                <span className="font-bold text-slate-800">৳{availBdt.toFixed(2)} BDT</span>
              </div>
              <div className="flex justify-between items-center">
                <span className="text-slate-500">Adjustment:</span>
                <span className={`font-bold font-mono ${adjustmentDirection === 'CREDIT' ? 'text-emerald-700' : 'text-rose-700'
                  }`}>
                  {adjustmentDirection === 'CREDIT' ? '+' : '-'}৳{parseFloat(adjustmentBdt || '0').toFixed(2)} BDT
                </span>
              </div>
              <div className="flex justify-between items-center pt-2 border-t border-slate-200">
                <span className="text-slate-700 font-semibold">New Estimated Balance:</span>
                <span className="font-bold text-slate-900 font-mono">
                  ৳{(
                    adjustmentDirection === 'CREDIT'
                      ? availBdt + (parseFloat(adjustmentBdt) || 0)
                      : availBdt - (parseFloat(adjustmentBdt) || 0)
                  ).toFixed(2)} BDT
                </span>
              </div>
              <div className="pt-2 border-t border-slate-200">
                <span className="text-slate-500 block text-[11px]">
                  Audit Reason / Note (Delivered to User via Telegram) <span className="text-rose-500">*</span>:
                </span>
                <textarea
                  rows={2}
                  required
                  value={adjustmentReason}
                  onChange={(e) => setAdjustmentReason(e.target.value)}
                  placeholder="Enter mandatory note to send to the user..."
                  className="w-full mt-1 text-xs rounded-lg border border-slate-200 p-2 bg-white focus:ring-2 focus:ring-brand-500 outline-none"
                />
                {!adjustmentReason.trim() && (
                  <p className="text-[11px] text-rose-600 mt-1">
                    A non-empty Audit Reason / Note is required to confirm this ledger mutation.
                  </p>
                )}
              </div>
            </div>

            <div className="p-3 bg-amber-50 border border-amber-200 rounded-xl text-amber-900 text-[11px] flex gap-2">
              <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
              <span>
                Double-entry transaction will be appended to the ledger and cannot be deleted or unlogged.
              </span>
            </div>

            <div className="flex justify-end gap-2 pt-2 border-t border-slate-100">
              <Button
                size="sm"
                variant="outline"
                onClick={() => setBalanceConfirmOpen(false)}
                disabled={balanceSubmitting}
              >
                Cancel
              </Button>
              <Button
                size="sm"
                variant="primary"
                isLoading={balanceSubmitting}
                disabled={balanceSubmitting || !adjustmentReason.trim()}
                onClick={handleExecuteBalanceAdjustment}
              >
                Confirm Ledger Mutation
              </Button>
            </div>
          </div>
        </Modal>
      )}

      {/* Dispute Resolution Modal */}
      {selectedDispute && (
        <Modal
          isOpen={true}
          onClose={() => setSelectedDispute(null)}
          title={`Update Dispute: ${selectedDispute.dispute_code || selectedDispute.dispute_id}`}
          maxWidth="max-w-md"
        >
          <div className="space-y-4">
            {disputeError && (
              <AlertBanner
                variant="error"
                title="Dispute Error"
                message={disputeError}
                onDismiss={() => setDisputeError(null)}
              />
            )}

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">
                Dispute Status
              </label>
              <select
                value={disputeTargetStatus}
                onChange={(e) => setDisputeTargetStatus(e.target.value)}
                className="w-full text-xs rounded-xl border border-slate-200 p-2.5 bg-white text-slate-800 font-medium outline-none focus:ring-2 focus:ring-brand-500"
              >
                <option value="RESOLVED">RESOLVED (Claim validated / remedy applied)</option>
                <option value="REJECTED">REJECTED (Claim invalidated)</option>
                <option value="IN_REVIEW">IN_REVIEW (Under investigation)</option>
              </select>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">
                Resolution Explanation Note
              </label>
              <textarea
                rows={3}
                placeholder="Required resolution details for the audit log..."
                value={disputeResolutionNote}
                onChange={(e) => setDisputeResolutionNote(e.target.value)}
                className="w-full text-xs rounded-xl border border-slate-200 p-2.5 outline-none focus:ring-2 focus:ring-brand-500"
              />
            </div>

            <div className="flex justify-end gap-2 pt-2 border-t border-slate-100">
              <Button
                size="sm"
                variant="outline"
                onClick={() => setSelectedDispute(null)}
                disabled={disputeSubmitting}
              >
                Cancel
              </Button>
              <Button
                size="sm"
                variant="primary"
                isLoading={disputeSubmitting}
                onClick={handleUpdateDisputeStatus}
              >
                Save Dispute Resolution
              </Button>
            </div>
          </div>
        </Modal>
      )}

      {/* Click-to-View Submitted / Product Breakdown Orders Modal */}
      {itemTypeModal && (
        <Modal
          isOpen={true}
          onClose={() => setItemTypeModal(null)}
          title={
            itemTypeModal === 'GPC'
              ? 'Submitted Google Play (GPC) Orders'
              : itemTypeModal === 'COUPON'
                ? 'Submitted In-App Coupon Orders'
                : itemTypeModal === 'AVAILABLE_GPC'
                  ? 'Available Google Play (GPC) Orders'
                  : itemTypeModal === 'AVAILABLE_COUPON'
                    ? 'Available In-App Coupon Orders'
                    : itemTypeModal === 'REFUNDED_GPC'
                      ? 'Refunded Google Play (GPC) Orders'
                      : 'Refunded In-App Coupon Orders'
          }
          maxWidth="max-w-4xl"
        >
          <div className="space-y-4">
            <p className="text-xs text-slate-500">
              Listing <span className="font-bold text-slate-800">{itemTypeModal.replace(/_/g, ' ')}</span> orders for user <span className="font-bold text-slate-800">{profile?.username ? `@${profile.username}` : (profile?.display_name || canonicalUserId)}</span>. Click copy on any Order ID or Code to copy to clipboard.
            </p>

            {(() => {
              const allGpc = ordersSummary.gpc_orders || ordersList.filter(o => !String(o.item_type || o.category || '').toUpperCase().includes('COUPON'));
              const allCoupon = ordersSummary.coupon_orders || ordersList.filter(o => String(o.item_type || o.category || '').toUpperCase().includes('COUPON'));
              const getOrdUnits = (ord) => {
                const rawU = ord?.usd_amount ?? ord?.product_amount ?? ord?.unit_amount ?? ord?.order_value_usd ?? ord?.amount_usd ?? ord?.exact_list_price ?? ord?.list_price ?? ord?.total_price ?? 0;
                const n = Number(rawU);
                return Number.isFinite(n) && n > 0 ? n : 0;
              };
              const filterAvailableToCap = (list, targetAvailRaw) => {
                const unpaid = list.filter((o) => {
                  const st = getNormalizedOrderStatus(o);
                  return !isRefundedOrderStatus(st) && isApprovedOrderStatus(st) && !o?.is_paid && !o?.paid_at && !o?.payout_code;
                });
                const seen = new Set();
                const deduped = [];
                for (const o of unpaid) {
                  const oid = o.order_code || o.order_id || o.id;
                  if (!oid || !seen.has(oid)) {
                    if (oid) seen.add(oid);
                    deduped.push(o);
                  }
                }
                deduped.sort((a, b) => String(b.created_at || b.purchase_date || '').localeCompare(String(a.created_at || a.purchase_date || '')));
                const targetAvail = Number(targetAvailRaw);
                if (!Number.isFinite(targetAvail) || targetAvail < 0) return deduped;
                if (targetAvail <= 0.0001) return [];
                const totalUnits = deduped.reduce((acc, o) => acc + getOrdUnits(o), 0);
                if (totalUnits <= targetAvail + 0.01) return deduped;
                const matched = [];
                let running = 0;
                for (const o of deduped) {
                  const u = getOrdUnits(o);
                  if (running + u <= targetAvail + 0.01) {
                    matched.push(o);
                    running += u;
                    if (Math.abs(targetAvail - running) <= 0.01) break;
                  }
                }
                return matched;
              };

              let rawList = [];
              if (itemTypeModal === 'GPC') {
                rawList = allGpc;
              } else if (itemTypeModal === 'COUPON') {
                rawList = allCoupon;
              } else if (itemTypeModal === 'AVAILABLE_GPC') {
                rawList = filterAvailableToCap(allGpc, profile?.available_gpc ?? finSummary?.available_gpc);
              } else if (itemTypeModal === 'AVAILABLE_COUPON') {
                rawList = filterAvailableToCap(allCoupon, profile?.available_coupon ?? finSummary?.available_coupon);
              } else if (itemTypeModal === 'REFUNDED_GPC') {
                rawList = allGpc.filter((o) => isRefundedOrderStatus(getNormalizedOrderStatus(o)));
              } else if (itemTypeModal === 'REFUNDED_COUPON') {
                rawList = allCoupon.filter((o) => isRefundedOrderStatus(getNormalizedOrderStatus(o)));
              }

              const seenIds = new Set();
              const uniqueList = [];
              for (const ord of (rawList || [])) {
                const id = ord.order_code || ord.order_id || ord.id;
                if (!id || !seenIds.has(id)) {
                  if (id) seenIds.add(id);
                  uniqueList.push(ord);
                }
              }

              if (!uniqueList || uniqueList.length === 0) {
                return (
                  <div className="py-8 text-center text-xs text-slate-400 bg-slate-50 rounded-xl border border-slate-100">
                    No submitted {itemTypeModal} orders found for this user.
                  </div>
                );
              }

              const getListedInfo = (ord) => {
                const rawListed = ord.listed_price ?? ord.exact_list_price ?? ord.list_price ?? ord.rounded_amount ?? ord.total_price;
                if (rawListed === null || rawListed === undefined || rawListed === '' || Number.isNaN(Number(rawListed))) {
                  return null;
                }
                const amount = Number(rawListed);
                const currency = String(ord.currency || '').trim().toUpperCase() || null;
                return { amount, currency };
              };

              const getUsdEquiv = (ord) => {
                const rawUsd = ord.usd_amount ?? ord.product_amount ?? ord.unit_amount ?? ord.order_value_usd ?? ord.amount_usd;
                if (rawUsd === null || rawUsd === undefined || rawUsd === '' || Number.isNaN(Number(rawUsd))) {
                  return null;
                }
                return Number(rawUsd);
              };

              const getRewardBdt = (ord) => {
                if (ord.reward_bdt !== null && ord.reward_bdt !== undefined && !Number.isNaN(Number(ord.reward_bdt))) {
                  return Number(ord.reward_bdt);
                }
                if (ord.reward_amount_minor !== null && ord.reward_amount_minor !== undefined && !Number.isNaN(Number(ord.reward_amount_minor))) {
                  return Number(ord.reward_amount_minor) / 100;
                }
                return null;
              };

              const listedByCurrency = {};
              let totalUsd = 0;
              let hasAnyUsd = false;
              let totalRewardBdt = 0;
              let hasAnyReward = false;

              for (const ord of uniqueList) {
                const listed = getListedInfo(ord);
                if (listed) {
                  const key = listed.currency || 'LISTED';
                  listedByCurrency[key] = (listedByCurrency[key] || 0) + listed.amount;
                }
                const usd = getUsdEquiv(ord);
                if (usd !== null) {
                  totalUsd += usd;
                  hasAnyUsd = true;
                }
                const rew = getRewardBdt(ord);
                if (rew !== null) {
                  totalRewardBdt += rew;
                  hasAnyReward = true;
                }
              }

              const listedSummaryParts = Object.entries(listedByCurrency).map(([curr, sum]) => {
                if (curr === 'BDT') return `৳${formatBdtAmount(sum)}`;
                if (curr === 'USD') return `$${sum.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`;
                if (curr === 'LISTED') return sum.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 });
                return `${curr} ${sum.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`;
              });

              return (
                <>
                  {/* Aggregate Summary Header */}
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 bg-slate-50 border border-slate-200 rounded-xl p-3">
                    <div>
                      <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Orders</div>
                      <div className="text-sm font-bold text-slate-800 mt-0.5">{uniqueList.length}</div>
                    </div>
                    <div>
                      <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Total Listed Price</div>
                      <div className="text-sm font-bold text-slate-800 mt-0.5 truncate" title={listedSummaryParts.join(' • ') || 'N/A'}>
                        {listedSummaryParts.length > 0 ? listedSummaryParts.join(' • ') : 'N/A'}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Total USD</div>
                      <div className="text-sm font-bold text-indigo-700 mt-0.5">
                        {hasAnyUsd ? `$${totalUsd.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 })}` : 'N/A'}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Total Reward (BDT)</div>
                      <div className="text-sm font-bold text-emerald-700 mt-0.5">
                        {hasAnyReward ? `৳${formatBdtAmount(totalRewardBdt)}` : 'N/A'}
                      </div>
                    </div>
                  </div>

                  <div className="max-h-96 overflow-y-auto border border-slate-200 rounded-xl">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-50 border-b border-slate-200 text-slate-500 uppercase text-[10px] font-bold">
                        <tr>
                          <th className="py-2 px-3">#</th>
                          <th className="py-2 px-3">GPA Order ID</th>
                          <th className="py-2 px-3">Order Code</th>
                          <th className="py-2 px-3">Listed Price</th>
                          <th className="py-2 px-3">USD Equiv.</th>
                          <th className="py-2 px-3">Status</th>
                          <th className="py-2 px-3">Reward</th>
                          <th className="py-2 px-3">Date</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 font-mono">
                        {uniqueList.map((ord, idx) => {
                          const gpaId = ord.order_id || ord.order_id_normalized || ord.developer_reference || ord.order_code || 'N/A';
                          const code = ord.order_code || ord.id || 'N/A';
                          const listed = getListedInfo(ord);
                          const listedText = listed
                            ? (listed.currency === 'BDT'
                              ? `৳${formatBdtAmount(listed.amount)}`
                              : listed.currency
                                ? `${listed.currency} ${listed.amount.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`
                                : listed.amount.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 }))
                            : 'N/A';
                          const usdVal = getUsdEquiv(ord);
                          const usdText = usdVal !== null
                            ? `$${usdVal.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`
                            : 'N/A';
                          const rewVal = getRewardBdt(ord);
                          const rew = rewVal !== null ? `৳${formatBdtAmount(rewVal)}` : 'N/A';
                          const st = String(ord.status || ord.submission_status || 'APPROVED').toUpperCase();
                          const isCopiedGpa = copiedId === `gpa-${idx}`;
                          const isCopiedCode = copiedId === `code-${idx}`;

                          return (
                            <tr key={`item-${idx}`} className="hover:bg-slate-50/60">
                              <td className="py-2 px-3 text-slate-400 font-sans">{idx + 1}</td>
                              <td className="py-2 px-3 font-semibold text-slate-800">
                                <div className="flex items-center gap-1.5">
                                  <span className="truncate max-w-[160px]" title={gpaId}>{gpaId}</span>
                                  <button
                                    type="button"
                                    onClick={() => handleCopy(gpaId, `gpa-${idx}`)}
                                    className="text-slate-400 hover:text-brand-600 p-0.5"
                                    title="Copy GPA Order ID"
                                  >
                                    {isCopiedGpa ? <Check className="w-3 h-3 text-emerald-600" /> : <Copy className="w-3 h-3" />}
                                  </button>
                                </div>
                              </td>
                              <td className="py-2 px-3 text-slate-600">
                                <div className="flex items-center gap-1.5">
                                  <span>{code}</span>
                                  <button
                                    type="button"
                                    onClick={() => handleCopy(code, `code-${idx}`)}
                                    className="text-slate-400 hover:text-brand-600 p-0.5"
                                    title="Copy Order Code"
                                  >
                                    {isCopiedCode ? <Check className="w-3 h-3 text-emerald-600" /> : <Copy className="w-3 h-3" />}
                                  </button>
                                </div>
                              </td>
                              <td className="py-2 px-3 text-slate-700 font-sans font-medium whitespace-nowrap">
                                {listedText}
                              </td>
                              <td className="py-2 px-3 text-indigo-700 font-sans font-semibold whitespace-nowrap">
                                {usdText}
                              </td>
                              <td className="py-2 px-3 font-sans">
                                {renderStatusBadge(st)}
                              </td>
                              <td className="py-2 px-3 text-emerald-700 font-sans font-bold whitespace-nowrap">
                                {rew}
                              </td>
                              <td className="py-2 px-3 text-slate-400 font-sans text-[11px] whitespace-nowrap">
                                {ord.created_at ? String(ord.created_at).split('T')[0] : 'N/A'}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </>
              );
            })()}

            <div className="flex justify-end pt-2 border-t border-slate-100">
              <Button
                size="sm"
                variant="outline"
                onClick={() => setItemTypeModal(null)}
              >
                Close
              </Button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}

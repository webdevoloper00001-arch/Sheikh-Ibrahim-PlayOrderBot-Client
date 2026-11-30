import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Zap,
  Power,
  ShieldAlert,
  Coins,
  CreditCard,
  User,
  Search,
  CheckCircle2,
  AlertTriangle,
  RefreshCw,
  Save,
  Sliders,
  DollarSign,
  ArrowRight,
  Edit2,
  Lock,
  Layers,
  ChevronRight,
  TrendingUp,
  Activity,
  X,
} from 'lucide-react';
import { Card, CardHeader, CardBody } from '../components/common/Card';
import { Badge } from '../components/common/Badge';
import { Button } from '../components/common/Button';
import { Input } from '../components/common/Input';
import { Modal } from '../components/common/Modal';
import { AlertBanner } from '../components/common/AlertBanner';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { UserInspectionDrawer } from '../components/UserInspectionDrawer';
import { settingsApi } from '../api/settings';
import { pricingApi } from '../api/pricing';
import { paymentMethodsApi } from '../api/payment_methods';
import { usersApi } from '../api/client';

export function BotHubPage({ onNavigate }) {
  // --- Loading & State ---
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [pageError, setPageError] = useState(null);
  const [successBanner, setSuccessBanner] = useState(null);

  // --- Master Bot Operations Toggles ---
  const [maintenanceMode, setMaintenanceMode] = useState(false);
  const [orderSubmissionsEnabled, setOrderSubmissionsEnabled] = useState(true);
  const [withdrawalsEnabled, setWithdrawalsEnabled] = useState(true);
  const [isTogglingSwitch, setIsTogglingSwitch] = useState(false);

  // Maintenance Confirmation Modal
  const [confirmMaintenanceModal, setConfirmMaintenanceModal] = useState({
    isOpen: false,
    pendingValue: false,
  });

  // --- Authoritative Rates Engine ---
  const [gpcRate, setGpcRate] = useState('80');
  const [couponRate, setCouponRate] = useState('60');
  const [usdRate, setUsdRate] = useState('120');
  const [isSavingRates, setIsSavingRates] = useState(false);
  const [ratesSuccessMsg, setRatesSuccessMsg] = useState(null);

  // --- Global Min / Max Withdrawal Bounds ---
  const [minWithdrawalBdt, setMinWithdrawalBdt] = useState('150');
  const [maxWithdrawalBdt, setMaxWithdrawalBdt] = useState('5000');
  const [isSavingWithdrawBounds, setIsSavingWithdrawBounds] = useState(false);

  // --- Payment Methods & Daily Quotas ---
  const [paymentMethods, setPaymentMethods] = useState([]);
  const [editingMethod, setEditingMethod] = useState(null);
  const [methodFormData, setMethodFormData] = useState({
    id: '',
    name: '',
    status: 'active',
    fee_pct: 0,
    min_amount_bdt: 150,
    max_amount_bdt: 25000,
    daily_limit_count: 0,
  });
  const [isSavingMethod, setIsSavingMethod] = useState(false);

  // --- Quick User Lookup & Custom Override Hub ---
  const [userSearchQuery, setUserSearchQuery] = useState('');
  const [isSearchingUser, setIsSearchingUser] = useState(false);
  const [selectedUser, setSelectedUser] = useState(null);
  const [userProfileData, setUserProfileData] = useState(null);
  const [customUserRate, setCustomUserRate] = useState('');
  const [userMethodLimits, setUserMethodLimits] = useState({});
  const [isSavingUserOverrides, setIsSavingUserOverrides] = useState(false);
  const [userOverrideSuccess, setUserOverrideSuccess] = useState(null);

  // Deep User Inspection Drawer
  const [inspectUserId, setInspectUserId] = useState(null);
  const [isInspectionDrawerOpen, setIsInspectionDrawerOpen] = useState(false);

  // --- Load authoritative state across all domains ---
  const loadAllHubData = useCallback(async () => {
    setPageError(null);
    try {
      const [settingsRes, pricingRes, methodsRes] = await Promise.all([
        settingsApi.get().catch(() => ({})),
        pricingApi.getRates().catch(() => ({})),
        paymentMethodsApi.list().catch(() => ({})),
      ]);

      // 1. Process Settings & Master Toggles
      if (settingsRes && Array.isArray(settingsRes.settings)) {
        const sMap = {};
        settingsRes.settings.forEach((s) => {
          if (s && s.key) sMap[s.key] = s.value;
        });

        setMaintenanceMode(sMap.maintenance_mode === true || sMap.maintenance_mode === 'true');
        setOrderSubmissionsEnabled(sMap.order_submissions_enabled !== false && sMap.order_submissions_enabled !== 'false');
        setWithdrawalsEnabled(sMap.withdrawal_requests_enabled !== false && sMap.withdrawal_requests_enabled !== 'false');

        if (sMap.rate_gpc_bdt !== undefined) setGpcRate(String(sMap.rate_gpc_bdt));
        if (sMap.rate_coupon_bdt !== undefined) setCouponRate(String(sMap.rate_coupon_bdt));

        if (sMap.min_withdrawal_bdt_paisa !== undefined) {
          setMinWithdrawalBdt(String(Math.round(parseInt(sMap.min_withdrawal_bdt_paisa, 10) / 100)));
        }
        if (sMap.max_withdrawal_bdt_paisa !== undefined) {
          setMaxWithdrawalBdt(String(Math.round(parseInt(sMap.max_withdrawal_bdt_paisa, 10) / 100)));
        }
      }

      // 2. Process Authoritative Pricing Rates
      if (pricingRes && pricingRes.rates) {
        if (pricingRes.rates.GPC?.rate_bdt) {
          setGpcRate(String(pricingRes.rates.GPC.rate_bdt));
        }
        if (pricingRes.rates.Coupon?.rate_bdt) {
          setCouponRate(String(pricingRes.rates.Coupon.rate_bdt));
        }
      }

      // 3. Process Payment Methods
      if (methodsRes && Array.isArray(methodsRes.payment_methods)) {
        setPaymentMethods(methodsRes.payment_methods);
      }
    } catch (err) {
      console.error('Failed to load Bot Control Hub data:', err);
      setPageError(err?.message || 'Failed to load Bot Control Hub data.');
    } finally {
      setIsLoading(false);
      setIsRefreshing(false);
    }
  }, []);

  useEffect(() => {
    loadAllHubData();
  }, [loadAllHubData]);

  const handleRefresh = async () => {
    setIsRefreshing(true);
    await loadAllHubData();
  };

  // --- Master Operations Toggle Handlers ---
  const handleToggleMaintenance = (pendingVal) => {
    if (pendingVal) {
      // Enabling maintenance mode is dangerous; show confirmation modal
      setConfirmMaintenanceModal({ isOpen: true, pendingValue: true });
    } else {
      executeToggleSetting('maintenance_mode', false, 'Disabled maintenance mode from Bot Hub');
    }
  };

  const executeToggleSetting = async (key, val, reason) => {
    setIsTogglingSwitch(true);
    try {
      await settingsApi.updateSingle(key, val, reason);
      if (key === 'maintenance_mode') setMaintenanceMode(val);
      if (key === 'order_submissions_enabled') setOrderSubmissionsEnabled(val);
      if (key === 'withdrawal_requests_enabled') setWithdrawalsEnabled(val);
      setSuccessBanner(`Operational switch '${key}' updated to ${val ? 'ENABLED' : 'PAUSED'}.`);
      setTimeout(() => setSuccessBanner(null), 4000);
    } catch (err) {
      setPageError(err?.message || `Failed to update switch ${key}`);
    } finally {
      setIsTogglingSwitch(false);
    }
  };

  // --- Save Authoritative Unified Rates ---
  const handleSaveRates = async (e) => {
    if (e) e.preventDefault();
    setIsSavingRates(true);
    setRatesSuccessMsg(null);
    try {
      const gpcVal = parseFloat(gpcRate) || 80;
      const couponVal = parseFloat(couponRate) || 60;

      // Update both settings service and pricing service to guarantee 100% sync
      await Promise.all([
        settingsApi.update(
          {
            rate_gpc_bdt: String(gpcVal),
            rate_coupon_bdt: String(couponVal),
          },
          undefined,
          'Unified rates updated via Bot Control Hub'
        ),
        pricingApi.updateRates(
          {
            GPC: String(gpcVal),
            Coupon: String(couponVal),
          },
          'Unified rates updated via Bot Control Hub'
        ),
      ]);

      setRatesSuccessMsg(`Rates saved and synchronized live to Telegram Bot: GPC = ৳${gpcVal}, Coupon = ৳${couponVal}.`);
      setTimeout(() => setRatesSuccessMsg(null), 5000);
    } catch (err) {
      setPageError(err?.message || 'Failed to save operational rates.');
    } finally {
      setIsSavingRates(false);
    }
  };

  // --- Save Global Min / Max Withdrawal Bounds ---
  const handleSaveWithdrawBounds = async () => {
    setIsSavingWithdrawBounds(true);
    try {
      const minPaisa = Math.round((parseFloat(minWithdrawalBdt) || 0) * 100);
      const maxPaisa = Math.round((parseFloat(maxWithdrawalBdt) || 0) * 100);

      if (minPaisa > maxPaisa) {
        throw new Error('Minimum withdrawal amount cannot exceed maximum withdrawal amount.');
      }

      await settingsApi.update(
        {
          min_withdrawal_bdt_paisa: String(minPaisa),
          max_withdrawal_bdt_paisa: String(maxPaisa),
        },
        undefined,
        'Updated global withdrawal bounds from Bot Hub'
      );

      setSuccessBanner(`Global withdrawal bounds updated: Min ৳${minWithdrawalBdt}, Max ৳${maxWithdrawalBdt}.`);
      setTimeout(() => setSuccessBanner(null), 4000);
    } catch (err) {
      setPageError(err?.message || 'Failed to update withdrawal bounds.');
    } finally {
      setIsSavingWithdrawBounds(false);
    }
  };

  // --- Payment Method Configure Modal & Quick Toggle ---
  const handleToggleMethodStatus = async (method) => {
    const nextStatus = method.status === 'active' ? 'inactive' : 'active';
    try {
      await paymentMethodsApi.update(method.id, {
        status: nextStatus,
        reason: `Admin toggled method ${method.id} to ${nextStatus}`,
      });
      setPaymentMethods((prev) =>
        prev.map((m) => (m.id === method.id ? { ...m, status: nextStatus } : m))
      );
      setSuccessBanner(`Payment method ${method.name || method.id} is now ${nextStatus.toUpperCase()}.`);
      setTimeout(() => setSuccessBanner(null), 3000);
    } catch (err) {
      setPageError(err?.message || 'Failed to toggle payment method.');
    }
  };

  const openMethodModal = (m) => {
    const dailyCount =
      m.daily_limit_count !== undefined && m.daily_limit_count !== null
        ? m.daily_limit_count
        : m.daily_withdrawal_limit !== undefined && m.daily_withdrawal_limit !== null
        ? m.daily_withdrawal_limit
        : m.max_daily_withdrawals ?? 0;

    setEditingMethod(m);
    setMethodFormData({
      id: m.id,
      name: m.name || '',
      status: m.status || 'active',
      fee_pct: m.fee_pct || 0,
      min_amount_bdt: m.min_amount_paisa ? Math.round(m.min_amount_paisa / 100) : 150,
      max_amount_bdt: m.max_amount_paisa ? Math.round(m.max_amount_paisa / 100) : 25000,
      daily_limit_count: dailyCount,
    });
  };

  const handleSaveMethodForm = async (e) => {
    if (e) e.preventDefault();
    if (!editingMethod) return;
    setIsSavingMethod(true);
    try {
      const minPaisa = Math.round((parseFloat(methodFormData.min_amount_bdt) || 0) * 100);
      const maxPaisa = Math.round((parseFloat(methodFormData.max_amount_bdt) || 0) * 100);
      const dailyCount = parseInt(methodFormData.daily_limit_count, 10) || 0;

      await paymentMethodsApi.update(editingMethod.id, {
        name: methodFormData.name,
        status: methodFormData.status,
        fee_pct: parseFloat(methodFormData.fee_pct) || 0,
        min_amount_paisa: minPaisa,
        max_amount_paisa: maxPaisa,
        daily_limit_count: dailyCount,
        daily_withdrawal_limit: dailyCount,
        max_daily_withdrawals: dailyCount,
        reason: 'Updated payment method via Bot Control Hub',
      });

      setSuccessBanner(`Payment method ${editingMethod.name || editingMethod.id} configured successfully.`);
      setEditingMethod(null);
      await loadAllHubData();
      setTimeout(() => setSuccessBanner(null), 4000);
    } catch (err) {
      setPageError(err?.message || 'Failed to save payment method configuration.');
    } finally {
      setIsSavingMethod(false);
    }
  };

  // --- Quick User Search & Lookup ---
  const handleUserSearch = async (e) => {
    if (e) e.preventDefault();
    if (!userSearchQuery.trim()) return;
    setIsSearchingUser(true);
    setUserOverrideSuccess(null);
    try {
      const query = userSearchQuery.trim();
      let foundUser = null;

      // 1. Try direct full profile if numeric telegram ID
      if (/^\d+$/.test(query)) {
        const fullRes = await usersApi.getFullProfile(query).catch(() => null);
        if (fullRes && fullRes.ok && fullRes.profile) {
          foundUser = fullRes.profile;
          setUserProfileData(fullRes);
        }
      }

      // 2. If not found, search via user list
      if (!foundUser) {
        const listRes = await usersApi.list({ search: query, limit: 1 });
        if (listRes && listRes.ok && Array.isArray(listRes.users) && listRes.users.length > 0) {
          const u = listRes.users[0];
          foundUser = u;
          const fullRes = await usersApi.getFullProfile(u.telegram_id || u.id).catch(() => null);
          if (fullRes && fullRes.ok) {
            setUserProfileData(fullRes);
          }
        }
      }

      if (foundUser) {
        setSelectedUser(foundUser);
        setCustomUserRate(
          foundUser.custom_rate_bdt !== undefined && foundUser.custom_rate_bdt !== null
            ? String(foundUser.custom_rate_bdt)
            : ''
        );
        setUserMethodLimits(foundUser.daily_method_limits || {});
      } else {
        setSelectedUser(null);
        setUserProfileData(null);
        setPageError(`No user found matching '${query}'.`);
      }
    } catch (err) {
      console.error('User lookup error:', err);
      setPageError(err?.message || 'Error searching for user.');
    } finally {
      setIsSearchingUser(false);
    }
  };

  // --- Save Custom User Overrides ---
  const handleSaveUserOverrides = async () => {
    if (!selectedUser) return;
    setIsSavingUserOverrides(true);
    setUserOverrideSuccess(null);
    try {
      const userId = selectedUser.telegram_id || selectedUser.id;
      const parsedRate = customUserRate.trim() === '' ? null : parseFloat(customUserRate);

      // Clean daily limits map: remove 0 or empty values
      const cleanedLimits = {};
      Object.entries(userMethodLimits).forEach(([k, v]) => {
        const num = parseInt(v, 10);
        if (!isNaN(num) && num > 0) {
          cleanedLimits[k] = num;
        }
      });

      const payload = {
        custom_rate_bdt: parsedRate,
        daily_method_limits: cleanedLimits,
        reason: 'Updated custom rates and withdrawal limits via Bot Control Hub',
      };

      const res = await usersApi.setStatus(userId, payload);
      if (res && res.ok) {
        setUserOverrideSuccess(`Custom overrides for ${selectedUser.first_name || userId} saved successfully.`);
        // Reload full user profile
        const fullRes = await usersApi.getFullProfile(userId).catch(() => null);
        if (fullRes && fullRes.ok) {
          setUserProfileData(fullRes);
          setSelectedUser(fullRes.profile);
        }
        setTimeout(() => setUserOverrideSuccess(null), 5000);
      } else {
        throw new Error(res?.message || 'Failed to save user overrides.');
      }
    } catch (err) {
      setPageError(err?.message || 'Failed to save user overrides.');
    } finally {
      setIsSavingUserOverrides(false);
    }
  };

  if (isLoading) {
    return <LoadingSpinner fullScreen message="Loading Bot Control Hub..." />;
  }

  return (
    <div className="space-y-6 max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6">
      {/* Page Header & Live Status */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-2 border-b border-slate-200">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-gradient-to-tr from-amber-500 to-brand-600 flex items-center justify-center text-white shadow-sm shadow-brand-500/20">
            <Zap className="w-5 h-5" />
          </div>
          <div>
            <h1 className="text-xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
              Bot Control Hub
              {maintenanceMode ? (
                <Badge variant="danger" size="sm" className="font-semibold">
                  Maintenance Active
                </Badge>
              ) : (
                <Badge variant="success" size="sm" className="font-semibold">
                  Live & Operational
                </Badge>
              )}
            </h1>
            <p className="text-xs text-slate-500 mt-0.5">
              Unified single-screen cockpit for live bot operations, rates, limits, and user overrides.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <Button
            variant="secondary"
            size="sm"
            onClick={handleRefresh}
            disabled={isRefreshing}
            className="flex items-center gap-1.5 text-xs"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
            Refresh Hub
          </Button>
        </div>
      </div>

      {/* Success & Error Banners */}
      {successBanner && (
        <AlertBanner
          variant="success"
          title="Operation Synchronized"
          message={successBanner}
          onClose={() => setSuccessBanner(null)}
        />
      )}
      {pageError && (
        <AlertBanner
          variant="danger"
          title="Error"
          message={pageError}
          onClose={() => setPageError(null)}
        />
      )}

      {/* SECTION 1: MASTER BOT OPERATIONS (3 Fast Toggles) */}
      <Card className="border border-slate-200 shadow-sm overflow-hidden">
        <CardHeader
          title="Master Bot Operations"
          subtitle="Instant global switches controlling live Telegram bot traffic and transactions"
          action={
            <span className="text-[11px] font-semibold text-slate-500 flex items-center gap-1">
              <Activity className="w-3.5 h-3.5 text-brand-600" />
              Live Bot Sync Active
            </span>
          }
        />
        <CardBody className="p-5">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
            {/* Toggle 1: Maintenance Mode */}
            <div
              className={`p-4 rounded-xl border transition-all ${
                maintenanceMode
                  ? 'bg-amber-50/70 border-amber-300'
                  : 'bg-white border-slate-200 hover:border-slate-300'
              }`}
            >
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <div
                    className={`w-8 h-8 rounded-lg flex items-center justify-center ${
                      maintenanceMode ? 'bg-amber-500 text-white' : 'bg-slate-100 text-slate-600'
                    }`}
                  >
                    <Power className="w-4 h-4" />
                  </div>
                  <div>
                    <h3 className="text-sm font-semibold text-slate-900">Maintenance Mode</h3>
                    <p className="text-[11px] text-slate-500">
                      {maintenanceMode ? 'Bot is in maintenance' : 'Normal operation'}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  disabled={isTogglingSwitch}
                  onClick={() => handleToggleMaintenance(!maintenanceMode)}
                  className={`relative inline-flex h-6 w-11 flex-shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                    maintenanceMode ? 'bg-amber-500' : 'bg-slate-200'
                  }`}
                >
                  <span
                    className={`inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
                      maintenanceMode ? 'translate-x-5' : 'translate-x-0'
                    }`}
                  />
                </button>
              </div>
              <p className="text-[11px] text-slate-500 mt-3 pt-3 border-t border-slate-100">
                When active, all bot commands display a maintenance notice and order processing is halted.
              </p>
            </div>

            {/* Toggle 2: Order Submissions */}
            <div
              className={`p-4 rounded-xl border transition-all ${
                orderSubmissionsEnabled
                  ? 'bg-white border-slate-200 hover:border-slate-300'
                  : 'bg-rose-50/60 border-rose-200'
              }`}
            >
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <div
                    className={`w-8 h-8 rounded-lg flex items-center justify-center ${
                      orderSubmissionsEnabled ? 'bg-emerald-500 text-white' : 'bg-rose-100 text-rose-600'
                    }`}
                  >
                    <Coins className="w-4 h-4" />
                  </div>
                  <div>
                    <h3 className="text-sm font-semibold text-slate-900">Order Submissions</h3>
                    <p className="text-[11px] text-slate-500">
                      {orderSubmissionsEnabled ? 'Accepting Orders' : 'Submissions Paused'}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  disabled={isTogglingSwitch}
                  onClick={() =>
                    executeToggleSetting(
                      'order_submissions_enabled',
                      !orderSubmissionsEnabled,
                      `Admin toggled order submissions to ${!orderSubmissionsEnabled}`
                    )
                  }
                  className={`relative inline-flex h-6 w-11 flex-shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                    orderSubmissionsEnabled ? 'bg-emerald-500' : 'bg-slate-200'
                  }`}
                >
                  <span
                    className={`inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
                      orderSubmissionsEnabled ? 'translate-x-5' : 'translate-x-0'
                    }`}
                  />
                </button>
              </div>
              <p className="text-[11px] text-slate-500 mt-3 pt-3 border-t border-slate-100">
                Controls whether users can submit GPA Google Play order IDs via the Telegram bot.
              </p>
            </div>

            {/* Toggle 3: Withdrawal Requests */}
            <div
              className={`p-4 rounded-xl border transition-all ${
                withdrawalsEnabled
                  ? 'bg-white border-slate-200 hover:border-slate-300'
                  : 'bg-rose-50/60 border-rose-200'
              }`}
            >
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <div
                    className={`w-8 h-8 rounded-lg flex items-center justify-center ${
                      withdrawalsEnabled ? 'bg-emerald-500 text-white' : 'bg-rose-100 text-rose-600'
                    }`}
                  >
                    <CreditCard className="w-4 h-4" />
                  </div>
                  <div>
                    <h3 className="text-sm font-semibold text-slate-900">Withdrawals</h3>
                    <p className="text-[11px] text-slate-500">
                      {withdrawalsEnabled ? 'Withdrawals Enabled' : 'Withdrawals Paused'}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  disabled={isTogglingSwitch}
                  onClick={() =>
                    executeToggleSetting(
                      'withdrawal_requests_enabled',
                      !withdrawalsEnabled,
                      `Admin toggled withdrawal requests to ${!withdrawalsEnabled}`
                    )
                  }
                  className={`relative inline-flex h-6 w-11 flex-shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                    withdrawalsEnabled ? 'bg-emerald-500' : 'bg-slate-200'
                  }`}
                >
                  <span
                    className={`inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
                      withdrawalsEnabled ? 'translate-x-5' : 'translate-x-0'
                    }`}
                  />
                </button>
              </div>
              <p className="text-[11px] text-slate-500 mt-3 pt-3 border-t border-slate-100">
                Controls whether users can submit payout requests across bKash, Nagad, Cellfin, etc.
              </p>
            </div>
          </div>
        </CardBody>
      </Card>

      {/* SECTION 2 & 3: GRID (Rates Engine + Global Withdrawal Bounds) */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Left Column (2 cols): Authoritative Rates Engine */}
        <div className="lg:col-span-2">
          <Card className="h-full border border-slate-200 shadow-sm flex flex-col">
            <CardHeader
              title="Authoritative Reward Rates Engine"
              subtitle="Single authoritative rate per item governing both operational payouts and bot display"
              action={
                <Badge variant="primary" size="sm">
                  Single Rate / Item
                </Badge>
              }
            />
            <CardBody className="p-5 flex-1 flex flex-col justify-between">
              {ratesSuccessMsg && (
                <div className="mb-4">
                  <AlertBanner
                    variant="success"
                    title="Rates Synchronized"
                    message={ratesSuccessMsg}
                    onClose={() => setRatesSuccessMsg(null)}
                  />
                </div>
              )}

              <div className="space-y-5">
                {/* GPC Rate Control */}
                <div className="p-4 rounded-xl bg-slate-50/80 border border-slate-200/80">
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mb-2">
                    <div>
                      <span className="text-xs font-bold text-slate-800 tracking-wide uppercase">
                        Google Play Card (GPC) Rate
                      </span>
                      <p className="text-[11px] text-slate-500">
                        Authoritative rate in BDT per 1 USD GPC balance
                      </p>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <Button
                        type="button"
                        size="xs"
                        variant="secondary"
                        onClick={() => setGpcRate(String(Math.max(1, parseFloat(gpcRate) - 5)))}
                      >
                        -5
                      </Button>
                      <Button
                        type="button"
                        size="xs"
                        variant="secondary"
                        onClick={() => setGpcRate(String(Math.max(1, parseFloat(gpcRate) - 1)))}
                      >
                        -1
                      </Button>
                      <input
                        type="number"
                        step="0.5"
                        min="1"
                        value={gpcRate}
                        onChange={(e) => setGpcRate(e.target.value)}
                        className="w-20 px-2 py-1 text-center font-bold text-sm text-slate-900 bg-white border border-slate-300 rounded-md focus:ring-1 focus:ring-brand-500"
                      />
                      <Button
                        type="button"
                        size="xs"
                        variant="secondary"
                        onClick={() => setGpcRate(String(parseFloat(gpcRate) + 1))}
                      >
                        +1
                      </Button>
                      <Button
                        type="button"
                        size="xs"
                        variant="secondary"
                        onClick={() => setGpcRate(String(parseFloat(gpcRate) + 5))}
                      >
                        +5
                      </Button>
                    </div>
                  </div>
                  <div className="text-[11px] text-slate-600 bg-white p-2 rounded border border-slate-200/60 flex items-center justify-between">
                    <span>Preview calculation:</span>
                    <span className="font-semibold text-brand-700">
                      $100 GPC = ৳{(parseFloat(gpcRate) * 100 || 0).toLocaleString('en-US', { minimumFractionDigits: 2 })} BDT
                    </span>
                  </div>
                </div>

                {/* Coupon Rate Control */}
                <div className="p-4 rounded-xl bg-slate-50/80 border border-slate-200/80">
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mb-2">
                    <div>
                      <span className="text-xs font-bold text-slate-800 tracking-wide uppercase">
                        Coupon Rate
                      </span>
                      <p className="text-[11px] text-slate-500">
                        Authoritative rate in BDT per 1 USD Coupon balance
                      </p>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <Button
                        type="button"
                        size="xs"
                        variant="secondary"
                        onClick={() => setCouponRate(String(Math.max(1, parseFloat(couponRate) - 5)))}
                      >
                        -5
                      </Button>
                      <Button
                        type="button"
                        size="xs"
                        variant="secondary"
                        onClick={() => setCouponRate(String(Math.max(1, parseFloat(couponRate) - 1)))}
                      >
                        -1
                      </Button>
                      <input
                        type="number"
                        step="0.5"
                        min="1"
                        value={couponRate}
                        onChange={(e) => setCouponRate(e.target.value)}
                        className="w-20 px-2 py-1 text-center font-bold text-sm text-slate-900 bg-white border border-slate-300 rounded-md focus:ring-1 focus:ring-brand-500"
                      />
                      <Button
                        type="button"
                        size="xs"
                        variant="secondary"
                        onClick={() => setCouponRate(String(parseFloat(couponRate) + 1))}
                      >
                        +1
                      </Button>
                      <Button
                        type="button"
                        size="xs"
                        variant="secondary"
                        onClick={() => setCouponRate(String(parseFloat(couponRate) + 5))}
                      >
                        +5
                      </Button>
                    </div>
                  </div>
                  <div className="text-[11px] text-slate-600 bg-white p-2 rounded border border-slate-200/60 flex items-center justify-between">
                    <span>Preview calculation:</span>
                    <span className="font-semibold text-brand-700">
                      $100 Coupon = ৳{(parseFloat(couponRate) * 100 || 0).toLocaleString('en-US', { minimumFractionDigits: 2 })} BDT
                    </span>
                  </div>
                </div>
              </div>

              {/* Instant Save & Sync Button */}
              <div className="pt-4 mt-4 border-t border-slate-100 flex items-center justify-between">
                <span className="text-[11px] text-slate-400">
                  Updates both operational payouts and bot profile displays simultaneously.
                </span>
                <Button
                  variant="primary"
                  size="sm"
                  onClick={handleSaveRates}
                  disabled={isSavingRates}
                  className="flex items-center gap-1.5"
                >
                  <Save className="w-3.5 h-3.5" />
                  {isSavingRates ? 'Synchronizing...' : 'Save & Sync Rates to Bot'}
                </Button>
              </div>
            </CardBody>
          </Card>
        </div>

        {/* Right Column (1 col): Global Withdrawal Bounds */}
        <div>
          <Card className="h-full border border-slate-200 shadow-sm flex flex-col justify-between">
            <CardHeader
              title="Global Withdrawal Bounds"
              subtitle="Authoritative minimum & maximum withdrawal limits (1 BDT = 100 paisa)"
            />
            <CardBody className="p-5 flex-1 flex flex-col justify-between space-y-4">
              <div className="space-y-4">
                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    Minimum Withdrawal (BDT)
                  </label>
                  <div className="relative">
                    <span className="absolute left-3 top-2.5 text-xs text-slate-400 font-semibold">৳</span>
                    <input
                      type="number"
                      min="1"
                      value={minWithdrawalBdt}
                      onChange={(e) => setMinWithdrawalBdt(e.target.value)}
                      className="w-full pl-7 pr-3 py-2 text-sm font-semibold text-slate-900 bg-white border border-slate-300 rounded-lg focus:ring-1 focus:ring-brand-500"
                    />
                  </div>
                  <p className="text-[10px] text-slate-400 mt-1">
                    Enforced in bot 'Withdraw Balance' & confirmation ({parseFloat(minWithdrawalBdt) * 100 || 0} paisa).
                  </p>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    Maximum Withdrawal (BDT)
                  </label>
                  <div className="relative">
                    <span className="absolute left-3 top-2.5 text-xs text-slate-400 font-semibold">৳</span>
                    <input
                      type="number"
                      min="1"
                      value={maxWithdrawalBdt}
                      onChange={(e) => setMaxWithdrawalBdt(e.target.value)}
                      className="w-full pl-7 pr-3 py-2 text-sm font-semibold text-slate-900 bg-white border border-slate-300 rounded-lg focus:ring-1 focus:ring-brand-500"
                    />
                  </div>
                  <p className="text-[10px] text-slate-400 mt-1">
                    Maximum allowed per single request ({parseFloat(maxWithdrawalBdt) * 100 || 0} paisa).
                  </p>
                </div>
              </div>

              <div className="pt-4 border-t border-slate-100 flex justify-end">
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={handleSaveWithdrawBounds}
                  disabled={isSavingWithdrawBounds}
                  className="w-full flex items-center justify-center gap-1.5"
                >
                  <Save className="w-3.5 h-3.5" />
                  {isSavingWithdrawBounds ? 'Saving...' : 'Update Withdrawal Bounds'}
                </Button>
              </div>
            </CardBody>
          </Card>
        </div>
      </div>

      {/* SECTION 4: PAYMENT METHODS & DAILY WITHDRAWAL LIMITS TABLE */}
      <Card className="border border-slate-200 shadow-sm overflow-hidden">
        <CardHeader
          title="Payment Methods & Daily Withdrawal Quotas"
          subtitle="Configure method limits, fees, active status, and daily withdrawal count caps per method"
          action={
            <Button
              variant="secondary"
              size="xs"
              onClick={() => onNavigate?.('payment-methods')}
              className="text-xs font-semibold text-brand-600"
            >
              Open Full Methods Module
            </Button>
          }
        />
        <CardBody className="p-0 overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
            <thead className="bg-slate-50 text-slate-500 font-semibold uppercase tracking-wider text-[10px]">
              <tr>
                <th className="px-5 py-3">Method</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Min Payout</th>
                <th className="px-4 py-3">Max Payout</th>
                <th className="px-4 py-3">Fee %</th>
                <th className="px-4 py-3">Daily Limit / User</th>
                <th className="px-5 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-slate-700 bg-white">
              {paymentMethods.length > 0 ? (
                paymentMethods.map((m) => {
                  const isActive = m.status === 'active';
                  const minBdt = m.min_amount_paisa ? (m.min_amount_paisa / 100).toFixed(0) : '0';
                  const maxBdt = m.max_amount_paisa ? (m.max_amount_paisa / 100).toFixed(0) : 'Unlimited';
                  const dailyCount =
                    m.daily_limit_count !== undefined && m.daily_limit_count !== null
                      ? m.daily_limit_count
                      : m.daily_withdrawal_limit !== undefined && m.daily_withdrawal_limit !== null
                      ? m.daily_withdrawal_limit
                      : m.max_daily_withdrawals ?? 0;

                  return (
                    <tr key={m.id} className="hover:bg-slate-50/70 transition-colors">
                      <td className="px-5 py-3.5 font-semibold text-slate-900">
                        <div className="flex items-center gap-2">
                          <CreditCard className="w-4 h-4 text-slate-400" />
                          <span>{m.name || m.id}</span>
                        </div>
                      </td>
                      <td className="px-4 py-3.5">
                        <button
                          type="button"
                          onClick={() => handleToggleMethodStatus(m)}
                          className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold cursor-pointer transition-colors ${
                            isActive
                              ? 'bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
                              : 'bg-slate-100 text-slate-500 hover:bg-slate-200'
                          }`}
                        >
                          <span
                            className={`w-1.5 h-1.5 rounded-full ${
                              isActive ? 'bg-emerald-500' : 'bg-slate-400'
                            }`}
                          />
                          {isActive ? 'Active' : 'Inactive'}
                        </button>
                      </td>
                      <td className="px-4 py-3.5 font-mono">৳{minBdt}</td>
                      <td className="px-4 py-3.5 font-mono">৳{maxBdt}</td>
                      <td className="px-4 py-3.5 font-mono">{m.fee_pct || 0}%</td>
                      <td className="px-4 py-3.5">
                        {dailyCount > 0 ? (
                          <span className="font-semibold text-slate-800 font-mono">
                            {dailyCount} / day
                          </span>
                        ) : (
                          <span className="text-slate-400 italic">Unlimited</span>
                        )}
                      </td>
                      <td className="px-5 py-3.5 text-right">
                        <Button
                          variant="secondary"
                          size="xs"
                          onClick={() => openMethodModal(m)}
                          className="flex items-center gap-1 text-[11px]"
                        >
                          <Edit2 className="w-3 h-3" />
                          Configure
                        </Button>
                      </td>
                    </tr>
                  );
                })
              ) : (
                <tr>
                  <td colSpan={7} className="px-5 py-8 text-center text-slate-400">
                    No payment methods configured.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </CardBody>
      </Card>

      {/* SECTION 5: QUICK USER OVERRIDE & ACTIVITY HUB */}
      <Card className="border border-slate-200 shadow-sm overflow-hidden">
        <CardHeader
          title="Quick User Rate & Withdrawal Limit Override"
          subtitle="Search any user by ID or username to inspect balance, set custom rates, and configure per-method daily limits"
          action={
            <Button
              variant="secondary"
              size="xs"
              onClick={() => onNavigate?.('users')}
              className="text-xs font-semibold text-brand-600"
            >
              Open Users Directory
            </Button>
          }
        />
        <CardBody className="p-5 space-y-5">
          {/* Search Bar */}
          <form onSubmit={handleUserSearch} className="flex gap-2 max-w-xl">
            <div className="relative flex-1">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
              <input
                type="text"
                placeholder="Enter Telegram ID (e.g. 560123456) or @username..."
                value={userSearchQuery}
                onChange={(e) => setUserSearchQuery(e.target.value)}
                className="w-full pl-9 pr-3 py-2 text-xs text-slate-900 bg-white border border-slate-300 rounded-lg focus:ring-1 focus:ring-brand-500 focus:outline-none"
              />
            </div>
            <Button
              type="submit"
              variant="primary"
              size="sm"
              disabled={isSearchingUser || !userSearchQuery.trim()}
              className="text-xs flex items-center gap-1.5"
            >
              {isSearchingUser ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Search className="w-3.5 h-3.5" />}
              Lookup User
            </Button>
          </form>

          {userOverrideSuccess && (
            <AlertBanner
              variant="success"
              title="User Overrides Updated"
              message={userOverrideSuccess}
              onClose={() => setUserOverrideSuccess(null)}
            />
          )}

          {/* User Details & Controls Card */}
          {selectedUser && (
            <div className="p-5 rounded-xl bg-slate-50 border border-slate-200 space-y-5">
              {/* Profile Bar */}
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-4 border-b border-slate-200">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 rounded-full bg-brand-100 text-brand-700 flex items-center justify-center font-bold text-sm">
                    {selectedUser.first_name ? selectedUser.first_name[0] : 'U'}
                  </div>
                  <div>
                    <h3 className="text-sm font-bold text-slate-900 flex items-center gap-2">
                      {selectedUser.first_name || 'User'}
                      <Badge
                        variant={selectedUser.status === 'ACTIVE' ? 'success' : 'danger'}
                        size="sm"
                      >
                        {selectedUser.status || 'ACTIVE'}
                      </Badge>
                    </h3>
                    <p className="text-[11px] text-slate-500">
                      ID: <span className="font-mono text-slate-700">{selectedUser.telegram_id || selectedUser.id}</span>
                      {selectedUser.username && (
                        <span> • @{selectedUser.username.replace('@', '')}</span>
                      )}
                    </p>
                  </div>
                </div>

                <div className="flex items-center gap-4">
                  <div className="text-right">
                    <p className="text-[10px] uppercase font-semibold text-slate-400">Available Balance</p>
                    <p className="text-sm font-bold text-emerald-600 font-mono">
                      ৳{userProfileData?.balance?.available_paisa
                        ? (userProfileData.balance.available_paisa / 100).toFixed(2)
                        : (selectedUser.available_balance_bdt || 0).toFixed(2)}{' '}
                      BDT
                    </p>
                  </div>
                  <Button
                    variant="secondary"
                    size="xs"
                    onClick={() => {
                      setInspectUserId(selectedUser.telegram_id || selectedUser.id);
                      setIsInspectionDrawerOpen(true);
                    }}
                    className="flex items-center gap-1 text-xs"
                  >
                    Open Full Profile
                    <ChevronRight className="w-3.5 h-3.5" />
                  </Button>
                </div>
              </div>

              {/* Overrides Controls Grid */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
                {/* 1. Custom Rate Control */}
                <div className="p-4 rounded-lg bg-white border border-slate-200 shadow-xs space-y-3">
                  <div className="flex items-center justify-between">
                    <div>
                      <h4 className="text-xs font-bold text-slate-800 uppercase tracking-wider">
                        Custom User Rate (BDT / USD)
                      </h4>
                      <p className="text-[11px] text-slate-500">
                        Override rate for this specific user's orders
                      </p>
                    </div>
                    {customUserRate ? (
                      <Badge variant="primary" size="sm">
                        Custom Active
                      </Badge>
                    ) : (
                      <Badge variant="secondary" size="sm">
                        Default (৳{gpcRate})
                      </Badge>
                    )}
                  </div>

                  <div className="flex items-center gap-2">
                    <input
                      type="number"
                      step="0.5"
                      placeholder={`Global default: ${gpcRate}`}
                      value={customUserRate}
                      onChange={(e) => setCustomUserRate(e.target.value)}
                      className="flex-1 px-3 py-1.5 text-xs text-slate-900 bg-white border border-slate-300 rounded-lg focus:ring-1 focus:ring-brand-500"
                    />
                    {customUserRate && (
                      <Button
                        type="button"
                        size="xs"
                        variant="secondary"
                        onClick={() => setCustomUserRate('')}
                        title="Reset to global default"
                      >
                        Reset
                      </Button>
                    )}
                  </div>
                </div>

                {/* 2. Per-Method Daily Limits Override */}
                <div className="p-4 rounded-lg bg-white border border-slate-200 shadow-xs space-y-3">
                  <div>
                    <h4 className="text-xs font-bold text-slate-800 uppercase tracking-wider">
                      User Daily Limits per Method
                    </h4>
                    <p className="text-[11px] text-slate-500">
                      Set maximum withdrawals allowed per day for each method
                    </p>
                  </div>

                  <div className="space-y-2 max-h-44 overflow-y-auto pr-1">
                    {paymentMethods.map((pm) => {
                      const userLimit = userMethodLimits[pm.id] !== undefined ? userMethodLimits[pm.id] : '';
                      return (
                        <div
                          key={pm.id}
                          className="flex items-center justify-between p-2 rounded bg-slate-50 border border-slate-100 text-xs"
                        >
                          <span className="font-semibold text-slate-700">{pm.name || pm.id}</span>
                          <div className="flex items-center gap-1.5">
                            <input
                              type="number"
                              min="0"
                              placeholder="Default"
                              value={userLimit}
                              onChange={(e) => {
                                const val = e.target.value;
                                setUserMethodLimits((prev) => ({
                                  ...prev,
                                  [pm.id]: val,
                                }));
                              }}
                              className="w-16 px-2 py-1 text-center font-mono text-xs bg-white border border-slate-300 rounded"
                            />
                            <span className="text-[10px] text-slate-400">/day</span>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              </div>

              {/* Save User Overrides Button */}
              <div className="flex justify-end pt-2">
                <Button
                  variant="primary"
                  size="sm"
                  onClick={handleSaveUserOverrides}
                  disabled={isSavingUserOverrides}
                  className="flex items-center gap-1.5"
                >
                  <Save className="w-3.5 h-3.5" />
                  {isSavingUserOverrides ? 'Saving Overrides...' : 'Save User Overrides'}
                </Button>
              </div>
            </div>
          )}
        </CardBody>
      </Card>

      {/* MODAL 1: Payment Method Configure Modal */}
      {editingMethod && (
        <Modal
          isOpen={Boolean(editingMethod)}
          onClose={() => setEditingMethod(null)}
          title={`Configure Payment Method: ${editingMethod.name || editingMethod.id}`}
        >
          <form onSubmit={handleSaveMethodForm} className="space-y-4">
            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">
                Display Name
              </label>
              <Input
                value={methodFormData.name}
                onChange={(e) => setMethodFormData({ ...methodFormData, name: e.target.value })}
                required
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">
                  Status
                </label>
                <select
                  value={methodFormData.status}
                  onChange={(e) => setMethodFormData({ ...methodFormData, status: e.target.value })}
                  className="w-full px-3 py-2 text-xs border border-slate-300 rounded-lg bg-white"
                >
                  <option value="active">Active</option>
                  <option value="inactive">Inactive</option>
                </select>
              </div>
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">
                  Processing Fee (%)
                </label>
                <Input
                  type="number"
                  step="0.1"
                  min="0"
                  value={methodFormData.fee_pct}
                  onChange={(e) => setMethodFormData({ ...methodFormData, fee_pct: e.target.value })}
                />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">
                  Min Payout (BDT)
                </label>
                <Input
                  type="number"
                  min="1"
                  value={methodFormData.min_amount_bdt}
                  onChange={(e) => setMethodFormData({ ...methodFormData, min_amount_bdt: e.target.value })}
                  required
                />
              </div>
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">
                  Max Payout (BDT)
                </label>
                <Input
                  type="number"
                  min="1"
                  value={methodFormData.max_amount_bdt}
                  onChange={(e) => setMethodFormData({ ...methodFormData, max_amount_bdt: e.target.value })}
                  required
                />
              </div>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">
                Daily Withdrawal Count Limit (Per User / Day)
              </label>
              <Input
                type="number"
                min="0"
                placeholder="0 = Unlimited"
                value={methodFormData.daily_limit_count}
                onChange={(e) => setMethodFormData({ ...methodFormData, daily_limit_count: e.target.value })}
              />
              <p className="text-[10px] text-slate-400 mt-1">
                Enter 0 or leave empty for unlimited withdrawals per day on this method.
              </p>
            </div>

            <div className="flex justify-end gap-2 pt-3 border-t border-slate-100">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => setEditingMethod(null)}
              >
                Cancel
              </Button>
              <Button
                type="submit"
                variant="primary"
                size="sm"
                disabled={isSavingMethod}
              >
                {isSavingMethod ? 'Saving...' : 'Save Configuration'}
              </Button>
            </div>
          </form>
        </Modal>
      )}

      {/* MODAL 2: Maintenance Mode Danger Confirmation Modal */}
      <Modal
        isOpen={confirmMaintenanceModal.isOpen}
        onClose={() => setConfirmMaintenanceModal({ isOpen: false, pendingValue: false })}
        title="Enable Maintenance Mode?"
      >
        <div className="space-y-4">
          <div className="flex items-start gap-3 p-3 rounded-lg bg-amber-50 text-amber-800 text-xs">
            <AlertTriangle className="w-5 h-5 text-amber-600 shrink-0 mt-0.5" />
            <div>
              <p className="font-bold">Warning: User Traffic Will Be Blocked</p>
              <p className="mt-1">
                Enabling Maintenance Mode will immediately present all Telegram bot users with a maintenance screen and halt order verification and payout processing.
              </p>
            </div>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button
              variant="secondary"
              size="sm"
              onClick={() => setConfirmMaintenanceModal({ isOpen: false, pendingValue: false })}
            >
              Cancel
            </Button>
            <Button
              variant="danger"
              size="sm"
              onClick={async () => {
                setConfirmMaintenanceModal({ isOpen: false, pendingValue: false });
                await executeToggleSetting('maintenance_mode', true, 'Enabled maintenance mode from Bot Hub');
              }}
            >
              Confirm Enable Maintenance
            </Button>
          </div>
        </div>
      </Modal>

      {/* DEEP INSPECTION DRAWER */}
      <UserInspectionDrawer
        userId={inspectUserId}
        isOpen={isInspectionDrawerOpen}
        onClose={() => setIsInspectionDrawerOpen(false)}
        onUserUpdated={() => {
          if (selectedUser) {
            handleUserSearch();
          }
        }}
      />
    </div>
  );
}

export default BotHubPage;

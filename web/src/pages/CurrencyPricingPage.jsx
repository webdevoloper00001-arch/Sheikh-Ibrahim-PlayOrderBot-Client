import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Coins,
  DollarSign,
  Plus,
  Edit2,
  Trash2,
  Power,
  History,
  RefreshCw,
  CheckCircle2,
  AlertTriangle,
  Search,
  Filter,
  ArrowRight,
  TrendingUp,
  Sliders,
  Info,
  Layers,
  Save,
  Calculator,
} from 'lucide-react';
import { Card, CardHeader, CardBody } from '../components/common/Card';
import { Badge } from '../components/common/Badge';
import { Button } from '../components/common/Button';
import { Input } from '../components/common/Input';
import { Modal } from '../components/common/Modal';
import { AlertBanner } from '../components/common/AlertBanner';
import { LoadingSpinner } from '../components/common/LoadingSpinner';
import { pricingApi } from '../api/pricing';
import { getCachedUser } from '../api/client';

export function CurrencyPricingPage() {
  const [activeTab, setActiveTab] = useState('currencies'); // 'currencies' | 'rates' | 'rules' | 'history'
  const [overview, setOverview] = useState(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);
  const [canEdit, setCanEdit] = useState(false);

  // --- Currencies State ---
  const [currencies, setCurrencies] = useState([]);
  const [currSearch, setCurrSearch] = useState('');
  const [currFilter, setCurrFilter] = useState('ALL'); // ALL, ACTIVE, INACTIVE
  const [isCurrModalOpen, setIsCurrModalOpen] = useState(false);
  const [editingCurr, setEditingCurr] = useState(null);
  const [currForm, setCurrForm] = useState({ code: '', name: '', symbol: '', ratio: '1.0', reason: '' });
  const [isCurrSubmitting, setIsCurrSubmitting] = useState(false);
  const [currModalError, setCurrModalError] = useState(null);

  // Delete Currency Modal
  const [deleteCurrTarget, setDeleteCurrTarget] = useState(null);
  const [deleteCurrReason, setDeleteCurrReason] = useState('');
  const [isDeletingCurr, setIsDeletingCurr] = useState(false);

  // --- Reward Rates State ---
  const [rates, setRates] = useState({});
  const [gpcEditRate, setGpcEditRate] = useState('80');
  const [couponEditRate, setCouponEditRate] = useState('70');
  const [binanceEditRate, setBinanceEditRate] = useState('129');
  const [rateReason, setRateReason] = useState('');
  const [isSavingRates, setIsSavingRates] = useState(false);
  const [previewImpact, setPreviewImpact] = useState(null);
  const [isPreviewLoading, setIsPreviewLoading] = useState(false);

  // --- Pricing Rules State ---
  const [rules, setRules] = useState([]);
  const [ruleSearch, setRuleSearch] = useState('');
  const [isRuleModalOpen, setIsRuleModalOpen] = useState(false);
  const [editingRule, setEditingRule] = useState(null);
  const [ruleForm, setRuleForm] = useState({
    name: '',
    currency: 'ALL',
    reward_type: 'ALL',
    min_price: '',
    max_price: '',
    calculation_mode: 'RATIO_RATE',
    multiplier: '1.0',
    fixed_reward_bdt: '',
    reason: '',
  });
  const [ruleModalError, setRuleModalError] = useState(null);
  const [isRuleSubmitting, setIsRuleSubmitting] = useState(false);
  const [deleteRuleTarget, setDeleteRuleTarget] = useState(null);
  const [deleteRuleReason, setDeleteRuleReason] = useState('');
  const [isDeletingRule, setIsDeletingRule] = useState(false);

  // --- History State ---
  const [historyLogs, setHistoryLogs] = useState([]);
  const [historyFilter, setHistoryFilter] = useState('ALL');

  // RBAC removed: all admins have full editing rights
  const user = getCachedUser();
  const isSuperAdmin = true;

  const loadData = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const [overviewRes, currsRes, ratesRes, rulesRes, histRes] = await Promise.all([
        pricingApi.getOverview(),
        pricingApi.listCurrencies(),
        pricingApi.getRates(),
        pricingApi.listRules(),
        pricingApi.getHistory({ limit: 50 }),
      ]);

      if (overviewRes && overviewRes.success) {
        setOverview(overviewRes.overview);
        setCanEdit(Boolean(overviewRes.can_edit));
      }
      if (currsRes && currsRes.success) {
        setCurrencies(currsRes.currencies || []);
      }
      if (ratesRes && ratesRes.success) {
        setRates(ratesRes.rates || {});
        if (ratesRes.rates?.GPC?.rate_bdt) setGpcEditRate(String(ratesRes.rates.GPC.rate_bdt));
        if (ratesRes.rates?.Coupon?.rate_bdt) setCouponEditRate(String(ratesRes.rates.Coupon.rate_bdt));
        if (ratesRes.binance_usdt_bdt_rate || ratesRes.binance_rate_bdt) {
          setBinanceEditRate(String(ratesRes.binance_usdt_bdt_rate || ratesRes.binance_rate_bdt));
        }
      }
      if (rulesRes && rulesRes.success) {
        setRules(rulesRes.rules || []);
      }
      if (histRes && histRes.success) {
        setHistoryLogs(histRes.history || []);
      }
    } catch (err) {
      console.error('Error loading currency & pricing data:', err);
      setError(err?.message || 'Failed to load pricing data.');
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  // Filtered Currencies
  const filteredCurrencies = useMemo(() => {
    return currencies.filter((c) => {
      const matchesSearch =
        currSearch === '' ||
        c.code.toLowerCase().includes(currSearch.toLowerCase()) ||
        (c.name && c.name.toLowerCase().includes(currSearch.toLowerCase()));
      const matchesFilter =
        currFilter === 'ALL' ||
        (currFilter === 'ACTIVE' && c.status === 'ACTIVE') ||
        (currFilter === 'INACTIVE' && c.status === 'INACTIVE');
      return matchesSearch && matchesFilter;
    });
  }, [currencies, currSearch, currFilter]);

  // Filtered Rules
  const filteredRules = useMemo(() => {
    return rules.filter((r) => {
      return (
        ruleSearch === '' ||
        (r.name && r.name.toLowerCase().includes(ruleSearch.toLowerCase())) ||
        (r.id && r.id.toLowerCase().includes(ruleSearch.toLowerCase())) ||
        (r.currency && r.currency.toLowerCase().includes(ruleSearch.toLowerCase()))
      );
    });
  }, [rules, ruleSearch]);

  // --- Handlers: Currencies ---
  const handleOpenAddCurr = () => {
    setEditingCurr(null);
    setCurrForm({ code: '', name: '', symbol: '', ratio: '1.0', reason: '' });
    setCurrModalError(null);
    setIsCurrModalOpen(true);
  };

  const handleOpenEditCurr = (c) => {
    setEditingCurr(c);
    setCurrForm({
      code: c.code,
      name: c.name || '',
      symbol: c.symbol || '',
      ratio: String(c.ratio || '1.0'),
      reason: '',
    });
    setCurrModalError(null);
    setIsCurrModalOpen(true);
  };

  const handleSaveCurr = async (e) => {
    e.preventDefault();
    setCurrModalError(null);
    setIsCurrSubmitting(true);
    try {
      if (editingCurr) {
        await pricingApi.updateCurrency(editingCurr.code, {
          ratio: currForm.ratio,
          name: currForm.name,
          symbol: currForm.symbol,
          reason: currForm.reason || 'Admin updated currency ratio/metadata',
        });
        setSuccessMsg(`Currency ${editingCurr.code} updated successfully.`);
      } else {
        await pricingApi.addCurrency({
          code: currForm.code.trim().toUpperCase(),
          name: currForm.name.trim(),
          symbol: currForm.symbol.trim(),
          ratio: currForm.ratio,
          reason: currForm.reason || 'Admin added currency',
        });
        setSuccessMsg(`Currency ${currForm.code.trim().toUpperCase()} added successfully.`);
      }
      setIsCurrModalOpen(false);
      loadData();
    } catch (err) {
      setCurrModalError(err?.message || 'Failed to save currency configuration.');
    } finally {
      setIsCurrSubmitting(false);
    }
  };

  const handleToggleCurr = async (c) => {
    const nextStatus = c.status === 'ACTIVE' ? 'INACTIVE' : 'ACTIVE';
    try {
      await pricingApi.toggleCurrency(c.code, nextStatus, `Admin toggled status to ${nextStatus}`);
      setSuccessMsg(`Currency ${c.code} is now ${nextStatus}.`);
      loadData();
    } catch (err) {
      setError(err?.message || 'Failed to toggle currency status.');
    }
  };

  const handleDeleteCurr = async () => {
    if (!deleteCurrTarget) return;
    setIsDeletingCurr(true);
    try {
      const res = await pricingApi.deleteCurrency(deleteCurrTarget.code, deleteCurrReason);
      if (res?.soft_disabled) {
        setSuccessMsg(res.message);
      } else {
        setSuccessMsg(`Currency ${deleteCurrTarget.code} deleted successfully.`);
      }
      setDeleteCurrTarget(null);
      setDeleteCurrReason('');
      loadData();
    } catch (err) {
      setError(err?.message || 'Failed to delete currency.');
    } finally {
      setIsDeletingCurr(false);
    }
  };

  // --- Handlers: Reward Rates ---
  const handlePreviewImpact = async (type, rate) => {
    setIsPreviewLoading(true);
    try {
      const res = await pricingApi.previewRateImpact(type, rate);
      if (res && res.success) {
        setPreviewImpact(res.impact);
      }
    } catch (err) {
      console.error('Impact preview error:', err);
    } finally {
      setIsPreviewLoading(false);
    }
  };

  const handleSaveRates = async (e) => {
    e.preventDefault();
    setIsSavingRates(true);
    setError(null);
    try {
      await pricingApi.updateRates(
        {
          GPC: gpcEditRate,
          Coupon: couponEditRate,
          Binance: binanceEditRate,
        },
        rateReason || 'Updated reward rates from control panel'
      );
      setSuccessMsg('Operational reward rates updated successfully.');
      setRateReason('');
      setPreviewImpact(null);
      loadData();
    } catch (err) {
      setError(err?.message || 'Failed to update reward rates.');
    } finally {
      setIsSavingRates(false);
    }
  };

  // --- Handlers: Pricing Rules ---
  const handleOpenAddRule = () => {
    setEditingRule(null);
    setRuleForm({
      name: '',
      currency: 'ALL',
      reward_type: 'ALL',
      min_price: '',
      max_price: '',
      calculation_mode: 'RATIO_RATE',
      multiplier: '1.0',
      fixed_reward_bdt: '',
      reason: '',
    });
    setRuleModalError(null);
    setIsRuleModalOpen(true);
  };

  const handleOpenEditRule = (r) => {
    setEditingRule(r);
    setRuleForm({
      name: r.name || '',
      currency: r.currency || 'ALL',
      reward_type: r.reward_type || 'ALL',
      min_price: r.min_price !== null && r.min_price !== undefined ? String(r.min_price) : '',
      max_price: r.max_price !== null && r.max_price !== undefined ? String(r.max_price) : '',
      calculation_mode: r.calculation_mode || 'RATIO_RATE',
      multiplier: String(r.multiplier || '1.0'),
      fixed_reward_bdt: r.fixed_reward_bdt !== null && r.fixed_reward_bdt !== undefined ? String(r.fixed_reward_bdt) : '',
      reason: '',
    });
    setRuleModalError(null);
    setIsRuleModalOpen(true);
  };

  const handleSaveRule = async (e) => {
    e.preventDefault();
    setRuleModalError(null);
    setIsRuleSubmitting(true);
    try {
      const payload = {
        name: ruleForm.name.trim(),
        currency: ruleForm.currency,
        reward_type: ruleForm.reward_type,
        min_price: ruleForm.min_price !== '' ? Number(ruleForm.min_price) : null,
        max_price: ruleForm.max_price !== '' ? Number(ruleForm.max_price) : null,
        calculation_mode: ruleForm.calculation_mode,
        multiplier: ruleForm.calculation_mode === 'MULTIPLIER' ? Number(ruleForm.multiplier) : 1.0,
        fixed_reward_bdt: ruleForm.calculation_mode === 'FIXED_REWARD' ? Number(ruleForm.fixed_reward_bdt) : null,
        reason: ruleForm.reason || 'Admin configured pricing rule',
      };

      if (editingRule) {
        await pricingApi.updateRule(editingRule.id, payload);
        setSuccessMsg(`Pricing rule ${editingRule.id} updated successfully.`);
      } else {
        await pricingApi.addRule(payload);
        setSuccessMsg('New pricing rule created successfully.');
      }
      setIsRuleModalOpen(false);
      loadData();
    } catch (err) {
      setRuleModalError(err?.message || 'Failed to save pricing rule.');
    } finally {
      setIsRuleSubmitting(false);
    }
  };

  const handleToggleRule = async (r) => {
    const nextStatus = r.status === 'ACTIVE' ? 'INACTIVE' : 'ACTIVE';
    try {
      await pricingApi.toggleRule(r.id, nextStatus, `Toggled rule status to ${nextStatus}`);
      setSuccessMsg(`Rule ${r.id} is now ${nextStatus}.`);
      loadData();
    } catch (err) {
      setError(err?.message || 'Failed to toggle rule.');
    }
  };

  const handleDeleteRule = async () => {
    if (!deleteRuleTarget) return;
    setIsDeletingRule(true);
    try {
      await pricingApi.deleteRule(deleteRuleTarget.id, deleteRuleReason);
      setSuccessMsg(`Pricing rule ${deleteRuleTarget.id} deleted successfully.`);
      setDeleteRuleTarget(null);
      setDeleteRuleReason('');
      loadData();
    } catch (err) {
      setError(err?.message || 'Failed to delete rule.');
    } finally {
      setIsDeletingRule(false);
    }
  };

  if (isLoading && !overview) {
    return (
      <div className="p-8">
        <LoadingSpinner message="Loading Currency & Pricing Configuration..." />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Top Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <div className="h-8 w-8 rounded-lg bg-brand-50 text-brand-600 flex items-center justify-center">
              <Coins className="w-5 h-5" />
            </div>
            <h1 className="text-xl font-bold text-slate-900 tracking-tight">
              Currency & Pricing Management
            </h1>
          </div>
          <p className="text-xs text-slate-500 mt-1">
            Authoritative control over multi-currency ratios, reward rates, and dynamic pricing rules.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            onClick={loadData}
            icon={RefreshCw}
            className={isLoading ? 'animate-spin' : ''}
          >
            Refresh
          </Button>
          {activeTab === 'currencies' && canEdit && (
            <Button variant="primary" size="sm" onClick={handleOpenAddCurr} icon={Plus}>
              Add Currency
            </Button>
          )}
          {activeTab === 'rules' && canEdit && (
            <Button variant="primary" size="sm" onClick={handleOpenAddRule} icon={Plus}>
              Add Pricing Rule
            </Button>
          )}
        </div>
      </div>

      {/* Notifications */}
      {error && <AlertBanner type="error" message={error} onDismiss={() => setError(null)} />}
      {successMsg && (
        <AlertBanner type="success" message={successMsg} onDismiss={() => setSuccessMsg(null)} />
      )}

      {/* Overview KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <Card className="p-4 border-slate-200">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-500 uppercase tracking-wider">GPC Rate</span>
            <span className="p-1.5 rounded-lg bg-emerald-50 text-emerald-600"><TrendingUp className="w-4 h-4" /></span>
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-900">৳{rates?.GPC?.rate_bdt || '80.00'}</span>
            <span className="text-xs text-slate-500">BDT / GPC</span>
          </div>
          <p className="text-[11px] text-emerald-600 mt-1 font-medium">Status: {rates?.GPC?.status || 'ACTIVE'}</p>
        </Card>

        <Card className="p-4 border-slate-200">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-500 uppercase tracking-wider">Coupon Rate</span>
            <span className="p-1.5 rounded-lg bg-blue-50 text-blue-600"><Coins className="w-4 h-4" /></span>
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-900">৳{rates?.Coupon?.rate_bdt || '70.00'}</span>
            <span className="text-xs text-slate-500">BDT / Coupon</span>
          </div>
          <p className="text-[11px] text-blue-600 mt-1 font-medium">Status: {rates?.Coupon?.status || 'ACTIVE'}</p>
        </Card>

        <Card className="p-4 border-slate-200">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-500 uppercase tracking-wider">Supported Currencies</span>
            <span className="p-1.5 rounded-lg bg-indigo-50 text-indigo-600"><DollarSign className="w-4 h-4" /></span>
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-900">{overview?.active_currencies_count || currencies.filter(c => c.status === 'ACTIVE').length}</span>
            <span className="text-xs text-slate-500">of {currencies.length} active</span>
          </div>
          <p className="text-[11px] text-slate-400 mt-1">USD, CHF, HKD, SAR, EUR, JPY, AUD...</p>
        </Card>

        <Card className="p-4 border-slate-200">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-500 uppercase tracking-wider">Pricing Rules</span>
            <span className="p-1.5 rounded-lg bg-purple-50 text-purple-600"><Sliders className="w-4 h-4" /></span>
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-900">{overview?.active_rules_count || rules.filter(r => r.status === 'ACTIVE').length}</span>
            <span className="text-xs text-slate-500">active rules</span>
          </div>
          <p className="text-[11px] text-slate-400 mt-1">Dynamic reward tiering</p>
        </Card>
      </div>

      {/* Tab Navigation */}
      <div className="border-b border-slate-200">
        <nav className="flex space-x-6">
          <button
            type="button"
            onClick={() => setActiveTab('currencies')}
            className={`pb-3 text-xs font-semibold tracking-wide border-b-2 transition-colors ${
              activeTab === 'currencies'
                ? 'border-brand-600 text-brand-700'
                : 'border-transparent text-slate-500 hover:text-slate-700 hover:border-slate-300'
            }`}
          >
            1. Currency Conversion ({currencies.length})
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('rates')}
            className={`pb-3 text-xs font-semibold tracking-wide border-b-2 transition-colors ${
              activeTab === 'rates'
                ? 'border-brand-600 text-brand-700'
                : 'border-transparent text-slate-500 hover:text-slate-700 hover:border-slate-300'
            }`}
          >
            2. Reward Rates
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('rules')}
            className={`pb-3 text-xs font-semibold tracking-wide border-b-2 transition-colors ${
              activeTab === 'rules'
                ? 'border-brand-600 text-brand-700'
                : 'border-transparent text-slate-500 hover:text-slate-700 hover:border-slate-300'
            }`}
          >
            3. Pricing Rules ({rules.length})
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('history')}
            className={`pb-3 text-xs font-semibold tracking-wide border-b-2 transition-colors ${
              activeTab === 'history'
                ? 'border-brand-600 text-brand-700'
                : 'border-transparent text-slate-500 hover:text-slate-700 hover:border-slate-300'
            }`}
          >
            4. Configuration History
          </button>
        </nav>
      </div>

      {/* TAB 1: CURRENCY CONVERSION */}
      {activeTab === 'currencies' && (
        <Card>
          <CardHeader>
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
              <div>
                <h2 className="text-sm font-bold text-slate-900">Configured Currencies & Conversion Ratios</h2>
                <p className="text-xs text-slate-500">
                  Formula: Reward Units = Listed Price ÷ Conversion Ratio. E.g. 8 HKD ÷ 8 = 1 Unit.
                </p>
              </div>

              <div className="flex items-center gap-2">
                <div className="relative">
                  <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400" />
                  <input
                    type="text"
                    placeholder="Search currencies..."
                    value={currSearch}
                    onChange={(e) => setCurrSearch(e.target.value)}
                    className="pl-8 pr-3 py-1.5 text-xs rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-brand-500 focus:border-brand-500"
                  />
                </div>
                <select
                  value={currFilter}
                  onChange={(e) => setCurrFilter(e.target.value)}
                  className="py-1.5 px-2.5 text-xs rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-brand-500 focus:border-brand-500 text-slate-600"
                >
                  <option value="ALL">All Status</option>
                  <option value="ACTIVE">Active Only</option>
                  <option value="INACTIVE">Inactive Only</option>
                </select>
              </div>
            </div>
          </CardHeader>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs text-slate-600 border-collapse">
              <thead className="bg-slate-50/75 border-b border-slate-200 text-[11px] font-bold text-slate-500 uppercase tracking-wider">
                <tr>
                  <th className="py-3 px-4">Code</th>
                  <th className="py-3 px-4">Name</th>
                  <th className="py-3 px-4">Symbol</th>
                  <th className="py-3 px-4">Conversion Ratio</th>
                  <th className="py-3 px-4">Effective Output</th>
                  <th className="py-3 px-4">Status</th>
                  <th className="py-3 px-4 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {filteredCurrencies.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-8 text-center text-slate-400">
                      No currencies found matching your criteria.
                    </td>
                  </tr>
                ) : (
                  filteredCurrencies.map((c) => (
                    <tr key={c.code} className="hover:bg-slate-50/50 transition-colors">
                      <td className="py-3 px-4 font-bold text-slate-900">
                        <div className="flex items-center gap-1.5">
                          <span>{c.code}</span>
                          {c.is_default && (
                            <span className="text-[10px] bg-slate-100 text-slate-600 px-1.5 py-0.5 rounded font-normal">
                              Base
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="py-3 px-4 font-medium text-slate-800">{c.name || c.code}</td>
                      <td className="py-3 px-4 font-mono text-slate-700">{c.symbol || '—'}</td>
                      <td className="py-3 px-4 font-mono font-semibold text-brand-700">
                        {c.ratio}:1
                      </td>
                      <td className="py-3 px-4 text-slate-500">
                        10 {c.code} = {(10 / Number(c.ratio || 1)).toFixed(2)} unit(s)
                      </td>
                      <td className="py-3 px-4">
                        <Badge variant={c.status === 'ACTIVE' ? 'success' : 'neutral'}>
                          {c.status}
                        </Badge>
                      </td>
                      <td className="py-3 px-4 text-right">
                        <div className="flex items-center justify-end gap-1.5">
                          {canEdit && (
                            <>
                              <button
                                type="button"
                                onClick={() => handleOpenEditCurr(c)}
                                title="Edit Ratio"
                                className="p-1 rounded text-slate-400 hover:text-brand-600 hover:bg-slate-100"
                              >
                                <Edit2 className="w-3.5 h-3.5" />
                              </button>
                              <button
                                type="button"
                                onClick={() => handleToggleCurr(c)}
                                title={c.status === 'ACTIVE' ? 'Deactivate' : 'Activate'}
                                className={`p-1 rounded ${
                                  c.status === 'ACTIVE'
                                    ? 'text-emerald-500 hover:text-amber-600 hover:bg-amber-50'
                                    : 'text-slate-400 hover:text-emerald-600 hover:bg-emerald-50'
                                }`}
                              >
                                <Power className="w-3.5 h-3.5" />
                              </button>
                              {!c.is_default && (
                                <button
                                  type="button"
                                  onClick={() => setDeleteCurrTarget(c)}
                                  title="Delete Currency"
                                  className="p-1 rounded text-slate-400 hover:text-rose-600 hover:bg-rose-50"
                                >
                                  <Trash2 className="w-3.5 h-3.5" />
                                </button>
                              )}
                            </>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {/* TAB 2: REWARD RATES */}
      {activeTab === 'rates' && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <div className="lg:col-span-2 space-y-6">
            <Card>
              <CardHeader>
                <h2 className="text-sm font-bold text-slate-900">Unified Reward Rate Configuration</h2>
                <p className="text-xs text-slate-500">
                  Configure the single authoritative BDT rate per item. This sets both user-facing bot/profile display rates and backend operational reward crediting (1 BDT = 100 paisa).
                </p>
              </CardHeader>
              <CardBody>
                <form onSubmit={handleSaveRates} className="space-y-4">
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                    <div>
                      <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                        Google Play Card (GPC) Rate (BDT)
                      </label>
                      <div className="relative">
                        <span className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400 text-xs font-bold">৳</span>
                        <input
                          type="number"
                          step="0.01"
                          min="1"
                          disabled={!canEdit}
                          value={gpcEditRate}
                          onChange={(e) => {
                            setGpcEditRate(e.target.value);
                            handlePreviewImpact('GPC', e.target.value);
                          }}
                          className="w-full pl-7 pr-3 py-2 text-xs font-semibold rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-brand-500 focus:border-brand-500 disabled:bg-slate-50"
                        />
                      </div>
                      <p className="text-[11px] text-slate-400 mt-1">Default rate: ৳80.00 BDT per GPC</p>
                    </div>

                    <div>
                      <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                        In-App Coupon Rate (BDT)
                      </label>
                      <div className="relative">
                        <span className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400 text-xs font-bold">৳</span>
                        <input
                          type="number"
                          step="0.01"
                          min="1"
                          disabled={!canEdit}
                          value={couponEditRate}
                          onChange={(e) => {
                            setCouponEditRate(e.target.value);
                            handlePreviewImpact('Coupon', e.target.value);
                          }}
                          className="w-full pl-7 pr-3 py-2 text-xs font-semibold rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-brand-500 focus:border-brand-500 disabled:bg-slate-50"
                        />
                      </div>
                      <p className="text-[11px] text-slate-400 mt-1">Default rate: ৳70.00 BDT per Coupon</p>
                    </div>

                    <div>
                      <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                        Binance USDT/BDT Rate (BDT per 1 USDT)
                      </label>
                      <div className="relative">
                        <span className="absolute left-3 top-1/2 -translate-y-1/2 text-amber-600 text-xs font-bold">৳</span>
                        <input
                          type="number"
                          step="0.01"
                          min="1"
                          disabled={!canEdit}
                          value={binanceEditRate}
                          onChange={(e) => {
                            setBinanceEditRate(e.target.value);
                            handlePreviewImpact('Binance', e.target.value);
                          }}
                          className="w-full pl-7 pr-3 py-2 text-xs font-semibold rounded-lg border border-amber-200 bg-amber-50/30 focus:outline-hidden focus:ring-1 focus:ring-amber-500 focus:border-amber-500 disabled:bg-slate-50"
                        />
                      </div>
                      <p className="text-[11px] text-slate-400 mt-1">Active Binance payout rate (1 USDT = ৳{binanceEditRate || '129'} BDT)</p>
                    </div>
                  </div>

                  {canEdit && (
                    <div>
                      <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                        Change Reason / Audit Note
                      </label>
                      <input
                        type="text"
                        placeholder="e.g. Market exchange rate adjustment approved by management"
                        value={rateReason}
                        onChange={(e) => setRateReason(e.target.value)}
                        className="w-full px-3 py-2 text-xs rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-brand-500 focus:border-brand-500"
                      />
                    </div>
                  )}

                  {canEdit && (
                    <div className="flex justify-end pt-2">
                      <Button
                        type="submit"
                        variant="success"
                        size="sm"
                        disabled={isSavingRates}
                        icon={Save}
                      >
                        {isSavingRates ? 'Saving Rates...' : 'Save Reward Rates'}
                      </Button>
                    </div>
                  )}
                </form>
              </CardBody>
            </Card>
          </div>

          {/* Rate Impact Preview Card */}
          <div className="space-y-6">
            <Card>
              <CardHeader>
                <div className="flex items-center gap-2">
                  <Calculator className="w-4 h-4 text-brand-600" />
                  <h3 className="text-sm font-bold text-slate-900">Live Impact Preview</h3>
                </div>
                <p className="text-xs text-slate-500">Calculated payout impact for sample order sizes</p>
              </CardHeader>
              <CardBody>
                {isPreviewLoading ? (
                  <LoadingSpinner message="Calculating impact..." />
                ) : previewImpact ? (
                  <div className="space-y-3">
                    <div className="p-2.5 rounded-lg bg-slate-50 border border-slate-200 text-xs">
                      <div className="flex justify-between font-semibold text-slate-800">
                        <span>{previewImpact.reward_type} Delta:</span>
                        <span className={previewImpact.rate_difference >= 0 ? 'text-emerald-600' : 'text-rose-600'}>
                          {previewImpact.rate_difference >= 0 ? '+' : ''}৳{previewImpact.rate_difference.toFixed(2)} ({previewImpact.percentage_change}%)
                        </span>
                      </div>
                    </div>

                    <div className="divide-y divide-slate-100 text-xs">
                      {previewImpact.samples?.map((s) => {
                        const isUsdtOut = previewImpact.output_currency === 'USDT';
                        return (
                          <div key={s.units} className="py-2 flex items-center justify-between">
                            <span className="font-medium text-slate-600">
                              {isUsdtOut ? `৳${s.units} BDT` : `${s.units} Unit(s)`}
                            </span>
                            <div className="flex items-center gap-2">
                              <span className="text-slate-400 line-through">
                                {isUsdtOut ? `${Number(s.current_bdt).toFixed(2)} USDT` : `৳${s.current_bdt}`}
                              </span>
                              <ArrowRight className="w-3 h-3 text-slate-400" />
                              <span className="font-bold text-slate-900">
                                {isUsdtOut ? `${Number(s.new_bdt).toFixed(2)} USDT` : `৳${s.new_bdt}`}
                              </span>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ) : (
                  <p className="text-xs text-slate-400 py-4 text-center">
                    Modify rate values above to calculate live order impact previews.
                  </p>
                )}
              </CardBody>
            </Card>
          </div>
        </div>
      )}

      {/* TAB 3: PRICING RULES */}
      {activeTab === 'rules' && (
        <Card>
          <CardHeader>
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
              <div>
                <h2 className="text-sm font-bold text-slate-900">Dynamic Pricing Rules</h2>
                <p className="text-xs text-slate-500">
                  Custom reward overrides by currency, listed price range, and calculation formula.
                </p>
              </div>

              <div className="flex items-center gap-2">
                <div className="relative">
                  <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400" />
                  <input
                    type="text"
                    placeholder="Search rules..."
                    value={ruleSearch}
                    onChange={(e) => setRuleSearch(e.target.value)}
                    className="pl-8 pr-3 py-1.5 text-xs rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-brand-500 focus:border-brand-500"
                  />
                </div>
              </div>
            </div>
          </CardHeader>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs text-slate-600 border-collapse">
              <thead className="bg-slate-50/75 border-b border-slate-200 text-[11px] font-bold text-slate-500 uppercase tracking-wider">
                <tr>
                  <th className="py-3 px-4">Rule ID</th>
                  <th className="py-3 px-4">Name</th>
                  <th className="py-3 px-4">Currency</th>
                  <th className="py-3 px-4">Price Range</th>
                  <th className="py-3 px-4">Reward Type</th>
                  <th className="py-3 px-4">Calculation Mode</th>
                  <th className="py-3 px-4">Status</th>
                  <th className="py-3 px-4 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {filteredRules.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="py-8 text-center text-slate-400">
                      No custom pricing rules configured. Standard base ratio rates are applied to all orders.
                    </td>
                  </tr>
                ) : (
                  filteredRules.map((r) => (
                    <tr key={r.id} className="hover:bg-slate-50/50 transition-colors">
                      <td className="py-3 px-4 font-mono font-bold text-slate-900">{r.id}</td>
                      <td className="py-3 px-4 font-medium text-slate-800">{r.name}</td>
                      <td className="py-3 px-4 font-semibold text-brand-700">{r.currency}</td>
                      <td className="py-3 px-4 text-slate-600 font-mono">
                        {r.min_price !== null ? `${r.min_price}` : '0'} – {r.max_price !== null ? `${r.max_price}` : '∞'}
                      </td>
                      <td className="py-3 px-4">
                        <Badge variant={r.reward_type === 'GPC' ? 'purple' : 'cyan'}>
                          {r.reward_type}
                        </Badge>
                      </td>
                      <td className="py-3 px-4 text-slate-600">
                        {r.calculation_mode === 'FIXED_REWARD' ? (
                          <span className="font-semibold text-emerald-700">Fixed ৳{r.fixed_reward_bdt}</span>
                        ) : r.calculation_mode === 'MULTIPLIER' ? (
                          <span className="font-semibold text-blue-700">{r.multiplier}x Multiplier</span>
                        ) : (
                          <span>Standard Ratio/Rate</span>
                        )}
                      </td>
                      <td className="py-3 px-4">
                        <Badge variant={r.status === 'ACTIVE' ? 'success' : 'neutral'}>
                          {r.status}
                        </Badge>
                      </td>
                      <td className="py-3 px-4 text-right">
                        <div className="flex items-center justify-end gap-1.5">
                          {canEdit && (
                            <>
                              <button
                                type="button"
                                onClick={() => handleOpenEditRule(r)}
                                title="Edit Rule"
                                className="p-1 rounded text-slate-400 hover:text-brand-600 hover:bg-slate-100"
                              >
                                <Edit2 className="w-3.5 h-3.5" />
                              </button>
                              <button
                                type="button"
                                onClick={() => handleToggleRule(r)}
                                title={r.status === 'ACTIVE' ? 'Deactivate' : 'Activate'}
                                className={`p-1 rounded ${
                                  r.status === 'ACTIVE'
                                    ? 'text-emerald-500 hover:text-amber-600 hover:bg-amber-50'
                                    : 'text-slate-400 hover:text-emerald-600 hover:bg-emerald-50'
                                }`}
                              >
                                <Power className="w-3.5 h-3.5" />
                              </button>
                              <button
                                type="button"
                                onClick={() => setDeleteRuleTarget(r)}
                                title="Delete Rule"
                                className="p-1 rounded text-slate-400 hover:text-rose-600 hover:bg-rose-50"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                            </>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {/* TAB 4: CONFIGURATION HISTORY */}
      {activeTab === 'history' && (
        <Card>
          <CardHeader>
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
              <div>
                <h2 className="text-sm font-bold text-slate-900">Configuration History & Audit Trail</h2>
                <p className="text-xs text-slate-500">
                  Immutable historical log of all currency ratio, reward rate, and pricing rule mutations.
                </p>
              </div>

              <select
                value={historyFilter}
                onChange={(e) => setHistoryFilter(e.target.value)}
                className="py-1.5 px-2.5 text-xs rounded-lg border border-slate-200 focus:outline-hidden text-slate-600"
              >
                <option value="ALL">All Actions</option>
                <option value="CURRENCY">Currencies</option>
                <option value="RATE">Reward Rates</option>
                <option value="RULE">Pricing Rules</option>
              </select>
            </div>
          </CardHeader>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs text-slate-600 border-collapse">
              <thead className="bg-slate-50/75 border-b border-slate-200 text-[11px] font-bold text-slate-500 uppercase tracking-wider">
                <tr>
                  <th className="py-3 px-4">Timestamp</th>
                  <th className="py-3 px-4">Action</th>
                  <th className="py-3 px-4">Entity</th>
                  <th className="py-3 px-4">Actor ID</th>
                  <th className="py-3 px-4">Change Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {historyLogs.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-8 text-center text-slate-400">
                      No configuration history recorded yet.
                    </td>
                  </tr>
                ) : (
                  historyLogs
                    .filter((l) => historyFilter === 'ALL' || l.action?.includes(historyFilter))
                    .map((log, idx) => (
                      <tr key={idx} className="hover:bg-slate-50/50 transition-colors">
                        <td className="py-3 px-4 font-mono text-slate-500">
                          {log.created_at || log.timestamp || '—'}
                        </td>
                        <td className="py-3 px-4 font-bold text-slate-800">
                          <Badge variant="neutral">{log.action}</Badge>
                        </td>
                        <td className="py-3 px-4 font-semibold text-slate-700">
                          {log.entity_type}: {log.entity_id}
                        </td>
                        <td className="py-3 px-4 font-mono text-slate-500">
                          {log.actor_telegram_id || log.actor_id || 'System'}
                        </td>
                        <td className="py-3 px-4 text-slate-600 max-w-xs truncate">
                          {log.details ? JSON.stringify(log.details) : '—'}
                        </td>
                      </tr>
                    ))
                )}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {/* MODAL: ADD / EDIT CURRENCY */}
      {isCurrModalOpen && (
        <Modal
          isOpen={isCurrModalOpen}
          onClose={() => setIsCurrModalOpen(false)}
          title={editingCurr ? `Edit Currency: ${editingCurr.code}` : 'Add New Currency'}
        >
          <form onSubmit={handleSaveCurr} className="space-y-4">
            {currModalError && <AlertBanner type="error" message={currModalError} />}

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">
                Currency Code (ISO 4217)
              </label>
              <input
                type="text"
                maxLength={3}
                required
                disabled={Boolean(editingCurr)}
                placeholder="e.g. CAD, SGD, AED"
                value={currForm.code}
                onChange={(e) => setCurrForm({ ...currForm, code: e.target.value.toUpperCase() })}
                className="w-full px-3 py-2 text-xs uppercase font-mono font-bold rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-brand-500 disabled:bg-slate-100"
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Currency Name</label>
                <input
                  type="text"
                  required
                  placeholder="e.g. Canadian Dollar"
                  value={currForm.name}
                  onChange={(e) => setCurrForm({ ...currForm, name: e.target.value })}
                  className="w-full px-3 py-2 text-xs rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-brand-500"
                />
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Symbol</label>
                <input
                  type="text"
                  placeholder="e.g. CA$, S$"
                  value={currForm.symbol}
                  onChange={(e) => setCurrForm({ ...currForm, symbol: e.target.value })}
                  className="w-full px-3 py-2 text-xs rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-brand-500"
                />
              </div>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">
                Conversion Ratio (Units per 1 Reward Unit)
              </label>
              <input
                type="number"
                step="0.0001"
                min="0.0001"
                required
                placeholder="e.g. 8.0 for HKD, 1.4 for AUD"
                value={currForm.ratio}
                onChange={(e) => setCurrForm({ ...currForm, ratio: e.target.value })}
                className="w-full px-3 py-2 text-xs font-mono font-bold rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-brand-500"
              />
              <p className="text-[11px] text-slate-400 mt-1">
                Example: If ratio is 8.0, an 80 {currForm.code || 'CUR'} order yields 10 units.
              </p>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">Change Reason</label>
              <input
                type="text"
                placeholder="Reason for audit trail"
                value={currForm.reason}
                onChange={(e) => setCurrForm({ ...currForm, reason: e.target.value })}
                className="w-full px-3 py-2 text-xs rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-brand-500"
              />
            </div>

            <div className="flex justify-end gap-2 pt-3 border-t border-slate-100">
              <Button type="button" variant="secondary" size="sm" onClick={() => setIsCurrModalOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" variant="primary" size="sm" disabled={isCurrSubmitting}>
                {isCurrSubmitting ? 'Saving...' : editingCurr ? 'Update Currency' : 'Add Currency'}
              </Button>
            </div>
          </form>
        </Modal>
      )}

      {/* MODAL: DELETE CURRENCY CONFIRMATION */}
      {deleteCurrTarget && (
        <Modal
          isOpen={Boolean(deleteCurrTarget)}
          onClose={() => setDeleteCurrTarget(null)}
          title={`Remove Currency: ${deleteCurrTarget.code}`}
        >
          <div className="space-y-4">
            <p className="text-xs text-slate-600">
              Are you sure you want to remove <strong>{deleteCurrTarget.code} ({deleteCurrTarget.name})</strong>?
            </p>
            <p className="text-[11px] text-amber-600 bg-amber-50 p-2.5 rounded-lg border border-amber-200">
              <strong>Data Safety Guard:</strong> If historical orders reference this currency, the system will automatically deactivate it instead of deleting it to preserve financial auditability.
            </p>

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">Reason for Deletion</label>
              <input
                type="text"
                placeholder="Required for audit logs"
                value={deleteCurrReason}
                onChange={(e) => setDeleteCurrReason(e.target.value)}
                className="w-full px-3 py-2 text-xs rounded-lg border border-slate-200 focus:outline-hidden"
              />
            </div>

            <div className="flex justify-end gap-2 pt-3 border-t border-slate-100">
              <Button variant="secondary" size="sm" onClick={() => setDeleteCurrTarget(null)}>
                Cancel
              </Button>
              <Button variant="danger" size="sm" disabled={isDeletingCurr} onClick={handleDeleteCurr}>
                {isDeletingCurr ? 'Processing...' : 'Confirm Remove'}
              </Button>
            </div>
          </div>
        </Modal>
      )}

      {/* MODAL: ADD / EDIT PRICING RULE */}
      {isRuleModalOpen && (
        <Modal
          isOpen={isRuleModalOpen}
          onClose={() => setIsRuleModalOpen(false)}
          title={editingRule ? `Edit Rule: ${editingRule.id}` : 'Create Pricing Rule'}
        >
          <form onSubmit={handleSaveRule} className="space-y-4">
            {ruleModalError && <AlertBanner type="error" message={ruleModalError} />}

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">Rule Name</label>
              <input
                type="text"
                required
                placeholder="e.g. High-Volume USD Discount Tier"
                value={ruleForm.name}
                onChange={(e) => setRuleForm({ ...ruleForm, name: e.target.value })}
                className="w-full px-3 py-2 text-xs rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-brand-500"
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Applicable Currency</label>
                <select
                  value={ruleForm.currency}
                  onChange={(e) => setRuleForm({ ...ruleForm, currency: e.target.value })}
                  className="w-full px-3 py-2 text-xs rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-brand-500"
                >
                  <option value="ALL">All Currencies</option>
                  {currencies.map((c) => (
                    <option key={c.code} value={c.code}>{c.code} ({c.name})</option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Reward Type</label>
                <select
                  value={ruleForm.reward_type}
                  onChange={(e) => setRuleForm({ ...ruleForm, reward_type: e.target.value })}
                  className="w-full px-3 py-2 text-xs rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-brand-500"
                >
                  <option value="ALL">All Types</option>
                  <option value="GPC">Google Play Card (GPC)</option>
                  <option value="COUPON">Coupon</option>
                </select>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Min Price</label>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  placeholder="e.g. 0.00"
                  value={ruleForm.min_price}
                  onChange={(e) => setRuleForm({ ...ruleForm, min_price: e.target.value })}
                  className="w-full px-3 py-2 text-xs rounded-lg border border-slate-200 focus:outline-hidden"
                />
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Max Price (Leave empty for no limit)</label>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  placeholder="e.g. 100.00"
                  value={ruleForm.max_price}
                  onChange={(e) => setRuleForm({ ...ruleForm, max_price: e.target.value })}
                  className="w-full px-3 py-2 text-xs rounded-lg border border-slate-200 focus:outline-hidden"
                />
              </div>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">Calculation Mode</label>
              <select
                value={ruleForm.calculation_mode}
                onChange={(e) => setRuleForm({ ...ruleForm, calculation_mode: e.target.value })}
                className="w-full px-3 py-2 text-xs rounded-lg border border-slate-200 focus:outline-hidden focus:ring-1 focus:ring-brand-500"
              >
                <option value="RATIO_RATE">Standard Ratio & Rate (Price ÷ Ratio × Rate)</option>
                <option value="MULTIPLIER">Multiplier on Base Reward (e.g. 1.1x promotional)</option>
                <option value="FIXED_REWARD">Fixed Reward BDT Amount</option>
              </select>
            </div>

            {ruleForm.calculation_mode === 'MULTIPLIER' && (
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Multiplier</label>
                <input
                  type="number"
                  step="0.01"
                  min="0.1"
                  required
                  placeholder="e.g. 1.10 for 10% bonus"
                  value={ruleForm.multiplier}
                  onChange={(e) => setRuleForm({ ...ruleForm, multiplier: e.target.value })}
                  className="w-full px-3 py-2 text-xs rounded-lg border border-slate-200 focus:outline-hidden"
                />
              </div>
            )}

            {ruleForm.calculation_mode === 'FIXED_REWARD' && (
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Fixed Reward (BDT)</label>
                <input
                  type="number"
                  step="0.01"
                  min="1"
                  required
                  placeholder="e.g. 500.00 BDT"
                  value={ruleForm.fixed_reward_bdt}
                  onChange={(e) => setRuleForm({ ...ruleForm, fixed_reward_bdt: e.target.value })}
                  className="w-full px-3 py-2 text-xs rounded-lg border border-slate-200 focus:outline-hidden"
                />
              </div>
            )}

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">Change Reason</label>
              <input
                type="text"
                placeholder="Reason for audit trail"
                value={ruleForm.reason}
                onChange={(e) => setRuleForm({ ...ruleForm, reason: e.target.value })}
                className="w-full px-3 py-2 text-xs rounded-lg border border-slate-200 focus:outline-hidden"
              />
            </div>

            <div className="flex justify-end gap-2 pt-3 border-t border-slate-100">
              <Button type="button" variant="secondary" size="sm" onClick={() => setIsRuleModalOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" variant="primary" size="sm" disabled={isRuleSubmitting}>
                {isRuleSubmitting ? 'Saving...' : editingRule ? 'Update Rule' : 'Create Rule'}
              </Button>
            </div>
          </form>
        </Modal>
      )}

      {/* MODAL: DELETE RULE CONFIRMATION */}
      {deleteRuleTarget && (
        <Modal
          isOpen={Boolean(deleteRuleTarget)}
          onClose={() => setDeleteRuleTarget(null)}
          title={`Delete Rule: ${deleteRuleTarget.id}`}
        >
          <div className="space-y-4">
            <p className="text-xs text-slate-600">
              Are you sure you want to remove rule <strong>{deleteRuleTarget.id} ({deleteRuleTarget.name})</strong>?
            </p>
            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">Reason for Deletion</label>
              <input
                type="text"
                placeholder="Required for audit logs"
                value={deleteRuleReason}
                onChange={(e) => setDeleteRuleReason(e.target.value)}
                className="w-full px-3 py-2 text-xs rounded-lg border border-slate-200 focus:outline-hidden"
              />
            </div>
            <div className="flex justify-end gap-2 pt-3 border-t border-slate-100">
              <Button variant="secondary" size="sm" onClick={() => setDeleteRuleTarget(null)}>
                Cancel
              </Button>
              <Button variant="danger" size="sm" disabled={isDeletingRule} onClick={handleDeleteRule}>
                {isDeletingRule ? 'Deleting...' : 'Confirm Delete'}
              </Button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}

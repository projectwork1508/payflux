import { useState, useEffect } from 'react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import { 
  Building2, 
  RefreshCw, 
  AlertTriangle, 
  CheckCircle, 
  XCircle, 
  Sliders, 
  ArrowDownLeft, 
  ArrowUpRight, 
  DollarSign, 
  ShieldCheck, 
  Search, 
  Zap, 
  Info,
  Clock,
  Check,
  TrendingUp,
  Percent
} from 'lucide-react';
import { toast } from 'sonner';
import adminAPI from '@/api/admin_api';

export default function VendorManagement() {
  const [activeTab, setActiveTab] = useState('PAYIN');
  const [payinVendors, setPayinVendors] = useState([]);
  const [payoutVendors, setPayoutVendors] = useState([]);
  const [summary, setSummary] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [searchTerm, setSearchTerm] = useState('');
  const [lastUpdated, setLastUpdated] = useState(null);

  // Editable limits local state: { [gateway_id + service_type]: limitValue }
  const [editLimits, setEditLimits] = useState({});
  const [savingKeys, setSavingKeys] = useState({});

  // Simulator state
  const [simService, setSimService] = useState('PAYIN');
  const [simPartner, setSimPartner] = useState('');
  const [simAmount, setSimAmount] = useState('');
  const [simResult, setSimResult] = useState(null);
  const [simLoading, setSimLoading] = useState(false);

  useEffect(() => {
    fetchVendorData();

    // Auto refresh every 30 seconds
    const interval = setInterval(() => {
      fetchVendorData(false);
    }, 30000);

    return () => clearInterval(interval);
  }, []);

  const fetchVendorData = async (showLoading = true) => {
    try {
      if (showLoading) setLoading(true);
      setRefreshing(true);

      const res = await adminAPI.getVendorManagementList();
      if (res.success) {
        setPayinVendors(res.payin_vendors || []);
        setPayoutVendors(res.payout_vendors || []);
        setSummary(res.summary || null);
        setLastUpdated(new Date());

        // Initialize editable limits state
        const initialLimits = {};
        (res.payin_vendors || []).forEach(v => {
          initialLimits[`PAYIN_${v.pg_partner}`] = v.daily_limit;
        });
        (res.payout_vendors || []).forEach(v => {
          initialLimits[`PAYOUT_${v.pg_partner}`] = v.daily_limit;
        });
        setEditLimits(initialLimits);

        // Preselect simulator partner if empty
        if (!simPartner && res.payin_vendors && res.payin_vendors.length > 0) {
          setSimPartner(res.payin_vendors[0].pg_partner);
        }
      } else {
        toast.error(res.message || 'Failed to fetch vendor data');
      }
    } catch (error) {
      console.error('Fetch vendor data error:', error);
      toast.error('Failed to load vendor management data');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  };

  const handleLimitChange = (serviceType, partner, value) => {
    const key = `${serviceType}_${partner}`;
    setEditLimits(prev => ({
      ...prev,
      [key]: value
    }));
  };

  const handlePresetSelect = (serviceType, partner, amount) => {
    const key = `${serviceType}_${partner}`;
    setEditLimits(prev => ({
      ...prev,
      [key]: amount
    }));
  };

  const handleSaveLimit = async (serviceType, partner, currentIsActive = true) => {
    const key = `${serviceType}_${partner}`;
    const limitVal = editLimits[key];

    if (limitVal === undefined || limitVal === '' || isNaN(limitVal)) {
      toast.error('Please enter a valid amount');
      return;
    }

    try {
      setSavingKeys(prev => ({ ...prev, [key]: true }));
      const payload = {
        service_type: serviceType,
        pg_partner: partner,
        daily_limit: parseFloat(limitVal),
        is_active: currentIsActive
      };

      const res = await adminAPI.setVendorLimit(payload);
      if (res.success) {
        toast.success(res.message || 'Limit updated successfully');
        await fetchVendorData(false);
      } else {
        toast.error(res.message || 'Failed to update limit');
      }
    } catch (error) {
      console.error('Save limit error:', error);
      toast.error('Failed to save vendor limit');
    } finally {
      setSavingKeys(prev => ({ ...prev, [key]: false }));
    }
  };

  const handleToggleLimit = async (serviceType, partner, newStatus) => {
    const key = `${serviceType}_${partner}`;
    try {
      setSavingKeys(prev => ({ ...prev, [key]: true }));
      const payload = {
        service_type: serviceType,
        pg_partner: partner,
        is_active: newStatus
      };

      const res = await adminAPI.toggleVendorLimit(payload);
      if (res.success) {
        toast.success(res.message || `Limit ${newStatus ? 'activated' : 'deactivated'}`);
        await fetchVendorData(false);
      } else {
        toast.error(res.message || 'Failed to toggle limit');
      }
    } catch (error) {
      console.error('Toggle limit error:', error);
      toast.error('Failed to update limit status');
    } finally {
      setSavingKeys(prev => ({ ...prev, [key]: false }));
    }
  };

  const handleRunSimulation = async (e) => {
    e.preventDefault();
    if (!simPartner) {
      toast.error('Please select an API / Gateway');
      return;
    }
    if (!simAmount || parseFloat(simAmount) <= 0) {
      toast.error('Please enter a valid test amount');
      return;
    }

    try {
      setSimLoading(true);
      setSimResult(null);
      const res = await adminAPI.checkVendorLimitPreview({
        service_type: simService,
        pg_partner: simPartner,
        amount: parseFloat(simAmount)
      });
      if (res.success) {
        setSimResult(res);
      } else {
        toast.error(res.message || 'Simulation check failed');
      }
    } catch (error) {
      console.error('Simulation check error:', error);
      toast.error('Failed to test limit');
    } finally {
      setSimLoading(false);
    }
  };

  const formatCurrency = (amount) => {
    return new Intl.NumberFormat('en-IN', {
      style: 'currency',
      currency: 'INR',
      maximumFractionDigits: 0
    }).format(amount || 0);
  };

  const formatNumber = (num) => {
    return new Intl.NumberFormat('en-IN').format(num || 0);
  };

  const currentVendors = activeTab === 'PAYIN' ? payinVendors : payoutVendors;
  const filteredVendors = currentVendors.filter(v => 
    v.name.toLowerCase().includes(searchTerm.toLowerCase()) ||
    v.pg_partner.toLowerCase().includes(searchTerm.toLowerCase())
  );

  return (
    <div className="space-y-6">
      {/* Top Banner / Title */}
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4 bg-gradient-to-r from-blue-900 via-indigo-900 to-slate-900 text-white p-6 rounded-2xl shadow-xl">
        <div className="space-y-1">
          <div className="flex items-center space-x-3">
            <div className="p-2.5 bg-blue-500/20 rounded-xl border border-blue-400/30 backdrop-blur-md">
              <Sliders className="h-7 w-7 text-blue-300" />
            </div>
            <div>
              <h1 className="text-2xl font-bold tracking-tight text-white flex items-center gap-2">
                Vendor Management
                <Badge className="bg-blue-500/30 text-blue-200 border-blue-400/40 text-xs px-2.5 py-0.5">
                  Daily Limits & Usage
                </Badge>
              </h1>
              <p className="text-sm text-blue-200/80">
                Configure amount limits for Payin and Payout APIs. When limit is completed, transactions are blocked automatically.
              </p>
            </div>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <div className="hidden sm:flex items-center text-xs text-blue-200 bg-white/10 px-3 py-1.5 rounded-lg border border-white/10 backdrop-blur-sm">
            <Clock className="w-3.5 h-3.5 mr-1.5 text-blue-300" />
            Daily Reset: 00:00 IST
          </div>
          <Button 
            onClick={() => fetchVendorData(true)} 
            disabled={refreshing}
            variant="outline"
            className="bg-white/10 border-white/20 text-white hover:bg-white/20 hover:text-white transition-all shadow-sm"
          >
            <RefreshCw className={`w-4 h-4 mr-2 ${refreshing ? 'animate-spin' : ''}`} />
            {refreshing ? 'Refreshing...' : 'Refresh'}
          </Button>
        </div>
      </div>

      {/* Summary KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {/* Total Payin Vendors */}
        <Card className="border border-blue-100/80 shadow-sm bg-gradient-to-br from-white to-blue-50/40">
          <CardContent className="p-5 flex items-center justify-between">
            <div className="space-y-1">
              <p className="text-xs font-semibold text-slate-500 uppercase tracking-wider">Payin Gateways</p>
              <div className="flex items-baseline space-x-2">
                <p className="text-2xl font-bold text-slate-900">{summary?.total_payin_vendors ?? payinVendors.length}</p>
                <span className="text-xs text-blue-600 font-medium">({summary?.payin_limits_active || 0} limits active)</span>
              </div>
              <p className="text-xs text-slate-500">Today: <span className="font-semibold text-slate-800">{formatCurrency(summary?.today_total_payin_used)}</span></p>
            </div>
            <div className="p-3 bg-blue-100 text-blue-700 rounded-xl">
              <ArrowDownLeft className="h-6 w-6" />
            </div>
          </CardContent>
        </Card>

        {/* Total Payout Vendors */}
        <Card className="border border-emerald-100/80 shadow-sm bg-gradient-to-br from-white to-emerald-50/40">
          <CardContent className="p-5 flex items-center justify-between">
            <div className="space-y-1">
              <p className="text-xs font-semibold text-slate-500 uppercase tracking-wider">Payout Gateways</p>
              <div className="flex items-baseline space-x-2">
                <p className="text-2xl font-bold text-slate-900">{summary?.total_payout_vendors ?? payoutVendors.length}</p>
                <span className="text-xs text-emerald-600 font-medium">({summary?.payout_limits_active || 0} limits active)</span>
              </div>
              <p className="text-xs text-slate-500">Today: <span className="font-semibold text-slate-800">{formatCurrency(summary?.today_total_payout_used)}</span></p>
            </div>
            <div className="p-3 bg-emerald-100 text-emerald-700 rounded-xl">
              <ArrowUpRight className="h-6 w-6" />
            </div>
          </CardContent>
        </Card>

        {/* Limits Reached Alert Card */}
        <Card className={`border shadow-sm transition-all ${
          (summary?.payin_limits_reached || 0) + (summary?.payout_limits_reached || 0) > 0 
            ? 'border-red-300 bg-red-50/70 shadow-red-100' 
            : 'border-slate-200/80 bg-white'
        }`}>
          <CardContent className="p-5 flex items-center justify-between">
            <div className="space-y-1">
              <p className="text-xs font-semibold text-slate-500 uppercase tracking-wider">Limits Completed</p>
              <div className="flex items-baseline space-x-2">
                <p className={`text-2xl font-bold ${
                  (summary?.payin_limits_reached || 0) + (summary?.payout_limits_reached || 0) > 0 
                    ? 'text-red-700' 
                    : 'text-slate-800'
                }`}>
                  {(summary?.payin_limits_reached || 0) + (summary?.payout_limits_reached || 0)}
                </p>
                <span className="text-xs text-slate-500">APIs reached limit</span>
              </div>
              <p className="text-xs text-slate-500">
                {(summary?.payin_limits_reached || 0) + (summary?.payout_limits_reached || 0) > 0 
                  ? '⚠️ Returning: API limit completed, Try again.' 
                  : 'All active APIs under limit'}
              </p>
            </div>
            <div className={`p-3 rounded-xl ${
              (summary?.payin_limits_reached || 0) + (summary?.payout_limits_reached || 0) > 0 
                ? 'bg-red-100 text-red-700 animate-pulse' 
                : 'bg-slate-100 text-slate-600'
            }`}>
              <AlertTriangle className="h-6 w-6" />
            </div>
          </CardContent>
        </Card>

        {/* Total Today's Successful Volume */}
        <Card className="border border-purple-100/80 shadow-sm bg-gradient-to-br from-white to-purple-50/40">
          <CardContent className="p-5 flex items-center justify-between">
            <div className="space-y-1">
              <p className="text-xs font-semibold text-slate-500 uppercase tracking-wider">Today's Total Volume</p>
              <p className="text-2xl font-bold text-slate-900">
                {formatCurrency((summary?.today_total_payin_used || 0) + (summary?.today_total_payout_used || 0))}
              </p>
              <p className="text-xs text-slate-500">
                IST: <span className="font-semibold text-slate-700">{new Date().toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })}</span>
              </p>
            </div>
            <div className="p-3 bg-purple-100 text-purple-700 rounded-xl">
              <TrendingUp className="h-6 w-6" />
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Main Tabs & Search Filter */}
      <div className="flex flex-col md:flex-row items-stretch md:items-center justify-between gap-4 bg-white p-4 rounded-xl border border-slate-200 shadow-sm">
        <div className="flex items-center space-x-2">
          <Button
            variant={activeTab === 'PAYIN' ? 'default' : 'outline'}
            onClick={() => setActiveTab('PAYIN')}
            className={`flex items-center gap-2 px-5 py-2.5 rounded-lg font-medium transition-all ${
              activeTab === 'PAYIN' 
                ? 'bg-blue-600 hover:bg-blue-700 text-white shadow-md shadow-blue-500/20' 
                : 'bg-white hover:bg-slate-50 text-slate-700 border-slate-200'
            }`}
          >
            <ArrowDownLeft className="h-4 w-4 text-blue-300" />
            <span>Payin APIs</span>
            <Badge className={`ml-1 text-xs px-2 py-0.5 ${
              activeTab === 'PAYIN' ? 'bg-blue-800 text-white' : 'bg-slate-100 text-slate-700'
            }`}>
              {payinVendors.length}
            </Badge>
          </Button>

          <Button
            variant={activeTab === 'PAYOUT' ? 'default' : 'outline'}
            onClick={() => setActiveTab('PAYOUT')}
            className={`flex items-center gap-2 px-5 py-2.5 rounded-lg font-medium transition-all ${
              activeTab === 'PAYOUT' 
                ? 'bg-emerald-600 hover:bg-emerald-700 text-white shadow-md shadow-emerald-500/20' 
                : 'bg-white hover:bg-slate-50 text-slate-700 border-slate-200'
            }`}
          >
            <ArrowUpRight className="h-4 w-4 text-emerald-300" />
            <span>Payout APIs</span>
            <Badge className={`ml-1 text-xs px-2 py-0.5 ${
              activeTab === 'PAYOUT' ? 'bg-emerald-800 text-white' : 'bg-slate-100 text-slate-700'
            }`}>
              {payoutVendors.length}
            </Badge>
          </Button>
        </div>

        {/* Search */}
        <div className="relative w-full md:w-72">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
          <Input
            placeholder={`Search ${activeTab.toLowerCase()} vendors...`}
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="pl-9 bg-slate-50 border-slate-200 focus:bg-white text-sm"
          />
        </div>
      </div>

      {/* Vendor Cards List */}
      {loading ? (
        <div className="flex flex-col items-center justify-center p-16 bg-white rounded-2xl border border-slate-200 shadow-sm space-y-3">
          <RefreshCw className="h-8 w-8 text-blue-600 animate-spin" />
          <p className="text-slate-600 font-medium">Loading vendor routing and limit configurations...</p>
        </div>
      ) : filteredVendors.length === 0 ? (
        <div className="text-center p-12 bg-white rounded-2xl border border-slate-200 shadow-sm">
          <Building2 className="h-12 w-12 text-slate-300 mx-auto mb-3" />
          <h3 className="text-base font-semibold text-slate-800">No {activeTab} vendors found</h3>
          <p className="text-sm text-slate-500 mt-1">
            {searchTerm ? `No results matching "${searchTerm}"` : 'No gateway partners configured in service routing routes yet.'}
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          {filteredVendors.map((vendor) => {
            const editKey = `${activeTab}_${vendor.pg_partner}`;
            const currentEditVal = editLimits[editKey] !== undefined ? editLimits[editKey] : vendor.daily_limit;
            const isSaving = savingKeys[editKey] || false;
            const hasLimit = vendor.daily_limit > 0;
            const isLimitActive = vendor.is_active;
            const isReached = vendor.is_limit_reached;

            // Determine progress bar color
            let progressColor = 'bg-blue-600';
            let statusBadge = (
              <Badge className="bg-slate-100 text-slate-600 hover:bg-slate-100 border-slate-200">
                No Limit Set
              </Badge>
            );

            if (hasLimit && !isLimitActive) {
              statusBadge = (
                <Badge className="bg-amber-100 text-amber-800 hover:bg-amber-100 border-amber-200">
                  Limit Paused
                </Badge>
              );
              progressColor = 'bg-slate-400';
            } else if (hasLimit && isLimitActive) {
              if (isReached || vendor.usage_percentage >= 100) {
                statusBadge = (
                  <Badge className="bg-red-600 text-white hover:bg-red-600 font-semibold shadow-sm animate-pulse">
                    Limit Completed
                  </Badge>
                );
                progressColor = 'bg-red-600';
              } else if (vendor.usage_percentage >= 80) {
                statusBadge = (
                  <Badge className="bg-amber-500 text-white hover:bg-amber-500 font-semibold shadow-sm">
                    Near Limit ({vendor.usage_percentage}%)
                  </Badge>
                );
                progressColor = 'bg-amber-500';
              } else {
                statusBadge = (
                  <Badge className="bg-emerald-600 text-white hover:bg-emerald-600 font-semibold shadow-sm">
                    Active ({vendor.usage_percentage}%)
                  </Badge>
                );
                progressColor = 'bg-emerald-500';
              }
            }

            return (
              <Card 
                key={vendor.pg_partner} 
                className={`overflow-hidden border transition-all duration-200 ${
                  isReached && isLimitActive 
                    ? 'border-red-400 bg-red-50/20 shadow-md shadow-red-100 ring-1 ring-red-300' 
                    : 'border-slate-200 hover:border-slate-300 hover:shadow-md bg-white'
                }`}
              >
                {/* Header */}
                <CardHeader className="p-5 pb-4 bg-slate-50/60 border-b border-slate-100">
                  <div className="flex items-start justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex items-center space-x-2">
                        <h3 className="text-lg font-bold text-slate-900">{vendor.name}</h3>
                        <Badge variant="outline" className="text-xs font-mono bg-white border-slate-300 text-slate-700">
                          {vendor.pg_partner}
                        </Badge>
                      </div>
                      <div className="flex items-center gap-2">
                        <Badge className={`text-xs ${
                          activeTab === 'PAYIN' ? 'bg-blue-100 text-blue-800' : 'bg-emerald-100 text-emerald-800'
                        }`}>
                          {activeTab}
                        </Badge>
                        <span className="text-xs text-slate-500">
                          {vendor.success_count} success txns today
                        </span>
                      </div>
                    </div>

                    <div className="flex flex-col items-end gap-1.5">
                      {statusBadge}
                      {/* Active Toggle */}
                      {hasLimit && (
                        <button
                          type="button"
                          onClick={() => handleToggleLimit(activeTab, vendor.pg_partner, !isLimitActive)}
                          disabled={isSaving}
                          className={`text-xs font-medium cursor-pointer underline transition-colors ${
                            isLimitActive ? 'text-amber-600 hover:text-amber-700' : 'text-emerald-600 hover:text-emerald-700'
                          }`}
                        >
                          {isLimitActive ? 'Pause Limit' : 'Enable Limit'}
                        </button>
                      )}
                    </div>
                  </div>
                </CardHeader>

                <CardContent className="p-5 space-y-4">
                  {/* Warning banner when limit completed */}
                  {isReached && isLimitActive && (
                    <div className="flex items-start space-x-2.5 p-3 rounded-xl bg-red-100 border border-red-200 text-red-900 text-xs">
                      <AlertTriangle className="h-4 w-4 text-red-600 shrink-0 mt-0.5" />
                      <div>
                        <span className="font-bold">API Limit Completed:</span> Incoming {activeTab.toLowerCase()} requests through this gateway are being rejected with error:{' '}
                        <code className="font-semibold bg-white px-1.5 py-0.5 rounded border border-red-300 text-red-700">
                          "API limit completed, Try again."
                        </code>
                      </div>
                    </div>
                  )}

                  {/* Real-time Usage Progress */}
                  <div className="space-y-2">
                    <div className="flex justify-between items-baseline text-xs font-medium">
                      <span className="text-slate-600">Today's Usage (Successful):</span>
                      <span className="text-slate-900 font-semibold font-mono">
                        {formatCurrency(vendor.today_used)}
                        {hasLimit ? ` / ${formatCurrency(vendor.daily_limit)}` : ' (No Limit)'}
                      </span>
                    </div>

                    <div className="w-full bg-slate-100 rounded-full h-3 overflow-hidden border border-slate-200">
                      <div 
                        className={`h-full transition-all duration-500 ${progressColor}`}
                        style={{ width: `${Math.min(100, vendor.usage_percentage)}%` }}
                      />
                    </div>

                    <div className="flex justify-between items-center text-xs text-slate-500 pt-0.5">
                      <span>{vendor.usage_percentage}% utilized</span>
                      {hasLimit && (
                        <span>
                          {vendor.remaining_limit !== null && vendor.remaining_limit > 0 ? (
                            <span className="text-emerald-600 font-medium">
                              Remaining: {formatCurrency(vendor.remaining_limit)}
                            </span>
                          ) : (
                            <span className="text-red-600 font-bold">
                              ₹0 remaining (Limit Completed)
                            </span>
                          )}
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Limit Input and Quick Presets */}
                  <div className="pt-2 border-t border-slate-100 space-y-2.5">
                    <div className="flex items-center justify-between">
                      <label className="text-xs font-bold text-slate-700 uppercase tracking-wide">
                        Set Daily Amount Limit (₹):
                      </label>
                      <span className="text-xs text-slate-400">0 = Unlimited</span>
                    </div>

                    <div className="flex gap-2">
                      <div className="relative flex-1">
                        <span className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400 font-semibold text-sm">₹</span>
                        <Input
                          type="number"
                          min="0"
                          step="1000"
                          placeholder="e.g. 50000"
                          value={currentEditVal}
                          onChange={(e) => handleLimitChange(activeTab, vendor.pg_partner, e.target.value)}
                          className="pl-8 font-mono font-medium text-slate-900 border-slate-300 focus:border-blue-500"
                        />
                      </div>
                      <Button
                        onClick={() => handleSaveLimit(activeTab, vendor.pg_partner, isLimitActive)}
                        disabled={isSaving}
                        className="bg-blue-600 hover:bg-blue-700 text-white font-medium px-4 shadow-sm"
                      >
                        {isSaving ? (
                          <RefreshCw className="h-4 w-4 animate-spin" />
                        ) : (
                          'Save Limit'
                        )}
                      </Button>
                    </div>

                    {/* Quick Presets */}
                    <div className="flex flex-wrap items-center gap-1.5 pt-1">
                      <span className="text-[11px] text-slate-400 mr-1">Presets:</span>
                      {[
                        { label: '₹25K', val: 25000 },
                        { label: '₹50K', val: 50000 },
                        { label: '₹1 Lakh', val: 100000 },
                        { label: '₹2 Lakh', val: 200000 },
                        { label: '₹5 Lakh', val: 500000 },
                        { label: 'No Limit (0)', val: 0 },
                      ].map(preset => (
                        <button
                          key={preset.val}
                          type="button"
                          onClick={() => handlePresetSelect(activeTab, vendor.pg_partner, preset.val)}
                          className={`text-xs px-2 py-0.5 rounded border transition-colors ${
                            Number(currentEditVal) === preset.val
                              ? 'bg-blue-50 text-blue-700 border-blue-300 font-semibold'
                              : 'bg-slate-50 text-slate-600 border-slate-200 hover:bg-slate-100'
                          }`}
                        >
                          {preset.label}
                        </button>
                      ))}
                    </div>
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}

      {/* Simulator / Verification Section */}
      <Card className="border border-indigo-100 bg-gradient-to-br from-white via-indigo-50/20 to-blue-50/30 shadow-md">
        <CardHeader className="p-6 pb-3 border-b border-indigo-100/60">
          <div className="flex items-center justify-between">
            <div className="space-y-1">
              <div className="flex items-center space-x-2">
                <Zap className="h-5 w-5 text-indigo-600" />
                <CardTitle className="text-lg font-bold text-slate-900">
                  Live Vendor Limit Verification & Simulator
                </CardTitle>
              </div>
              <CardDescription className="text-xs text-slate-600">
                Test whether an amount will be accepted or rejected with <span className="font-mono text-red-600 font-semibold">"API limit completed, Try again."</span> for any configured API.
              </CardDescription>
            </div>
            <Badge variant="outline" className="bg-indigo-50 text-indigo-700 border-indigo-200 text-xs">
              Live Test Tool
            </Badge>
          </div>
        </CardHeader>

        <CardContent className="p-6">
          <form onSubmit={handleRunSimulation} className="grid grid-cols-1 md:grid-cols-4 gap-4 items-end">
            <div>
              <label className="text-xs font-semibold text-slate-700 mb-1.5 block">Service Type</label>
              <select
                value={simService}
                onChange={(e) => {
                  setSimService(e.target.value);
                  setSimResult(null);
                  const partnerList = e.target.value === 'PAYIN' ? payinVendors : payoutVendors;
                  if (partnerList.length > 0) setSimPartner(partnerList[0].pg_partner);
                }}
                className="w-full h-10 px-3 rounded-md border border-slate-300 bg-white text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 font-medium"
              >
                <option value="PAYIN">PAYIN</option>
                <option value="PAYOUT">PAYOUT</option>
              </select>
            </div>

            <div>
              <label className="text-xs font-semibold text-slate-700 mb-1.5 block">Vendor Gateway</label>
              <select
                value={simPartner}
                onChange={(e) => {
                  setSimPartner(e.target.value);
                  setSimResult(null);
                }}
                className="w-full h-10 px-3 rounded-md border border-slate-300 bg-white text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 font-medium"
              >
                {(simService === 'PAYIN' ? payinVendors : payoutVendors).map(v => (
                  <option key={v.pg_partner} value={v.pg_partner}>
                    {v.name} ({v.pg_partner}) {v.daily_limit > 0 ? `[Limit: ₹${v.daily_limit}]` : '[No Limit]'}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="text-xs font-semibold text-slate-700 mb-1.5 block">Test Amount (₹)</label>
              <div className="relative">
                <span className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400 font-semibold text-sm">₹</span>
                <Input
                  type="number"
                  min="1"
                  placeholder="e.g. 50000"
                  value={simAmount}
                  onChange={(e) => {
                    setSimAmount(e.target.value);
                    setSimResult(null);
                  }}
                  className="pl-8 h-10 font-mono font-medium border-slate-300"
                />
              </div>
            </div>

            <div>
              <Button
                type="submit"
                disabled={simLoading}
                className="w-full h-10 bg-indigo-600 hover:bg-indigo-700 text-white font-semibold shadow-md shadow-indigo-500/20"
              >
                {simLoading ? (
                  <RefreshCw className="h-4 w-4 animate-spin mr-2" />
                ) : (
                  <Zap className="h-4 w-4 mr-2" />
                )}
                Check Limit
              </Button>
            </div>
          </form>

          {/* Simulation Output */}
          {simResult && (
            <div className={`mt-5 p-4 rounded-xl border transition-all ${
              simResult.is_allowed 
                ? 'bg-emerald-50 border-emerald-200 text-emerald-900' 
                : 'bg-red-50 border-red-200 text-red-900'
            }`}>
              <div className="flex items-start space-x-3">
                {simResult.is_allowed ? (
                  <CheckCircle className="h-5 w-5 text-emerald-600 shrink-0 mt-0.5" />
                ) : (
                  <XCircle className="h-5 w-5 text-red-600 shrink-0 mt-0.5" />
                )}
                <div className="space-y-1 flex-1">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-sm">
                      {simResult.is_allowed ? 'Transaction Allowed ✅' : 'Transaction Blocked (Limit Completed) ❌'}
                    </span>
                    <Badge className={simResult.is_allowed ? 'bg-emerald-600 text-white' : 'bg-red-600 text-white'}>
                      {simResult.is_allowed ? 'Status: 200 OK' : 'Status: 400 Bad Request'}
                    </Badge>
                  </div>

                  <p className="text-sm font-medium">
                    Response Message: <span className="font-mono font-bold">{simResult.message}</span>
                  </p>

                  <div className="text-xs text-slate-600 grid grid-cols-1 sm:grid-cols-3 gap-2 pt-2 border-t border-slate-200/60 font-mono">
                    <div>Today's Used: <span className="font-bold">{formatCurrency(simResult.today_used)}</span></div>
                    <div>Requested: <span className="font-bold">{formatCurrency(simResult.requested_amount)}</span></div>
                    <div>Daily Limit: <span className="font-bold">{simResult.daily_limit > 0 ? formatCurrency(simResult.daily_limit) : 'Unlimited'}</span></div>
                  </div>
                </div>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Info Card explaining logic */}
      <Card className="border border-slate-200 bg-slate-50/60">
        <CardContent className="p-4 text-xs text-slate-600 space-y-1.5">
          <div className="flex items-center space-x-2 font-semibold text-slate-800">
            <Info className="h-4 w-4 text-blue-600" />
            <span>How Vendor Limits Work</span>
          </div>
          <ul className="list-disc pl-5 space-y-1 text-slate-600">
            <li><strong>Payin:</strong> When an amount limit (e.g. ₹50,000) is set for an API, successful payin transactions for today are tracked. Once the daily limit is exhausted or an order exceeds it, order creation is blocked and returns <span className="font-mono font-semibold text-red-600">"API limit completed, Try again."</span>.</li>
            <li><strong>Payout:</strong> In Client Direct Payout, when the requested payout exceeds the configured gateway daily limit, the transaction is rejected without debiting merchant wallet and returns <span className="font-mono font-semibold text-red-600">"API limit completed, Try again."</span>.</li>
            <li><strong>Admin Payout:</strong> Admin personal payout is unrestricted and will continue working fine without limit blocks.</li>
            <li><strong>Daily Reset:</strong> All volume counters automatically reset at 00:00 midnight IST every day. Limits can be updated or toggled at any time.</li>
          </ul>
        </CardContent>
      </Card>
    </div>
  );
}

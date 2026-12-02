import { useState, useEffect } from 'react'
import { Link } from 'react-router-dom'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Button } from '@/components/ui/button'
import { 
  TrendingUp, TrendingDown, DollarSign, 
  ArrowUpRight, ArrowDownRight, Clock, RefreshCw, Wallet,
  CheckCircle2, AlertCircle, XCircle, Activity, CreditCard, ShieldCheck, BarChart3,
  ArrowLeftRight
} from 'lucide-react'
import { formatCurrency } from '@/lib/utils'
import clientAPI from '@/api/client_api'
import { toast } from 'sonner'

const TimeRangeStats = ({ title, data }) => (
  <Card className="relative overflow-hidden bg-white/80 backdrop-blur-xl border border-slate-200/60 shadow-[0_8px_30px_rgb(0,0,0,0.04)] hover:shadow-[0_15px_40px_rgb(0,0,0,0.08)] transition-all duration-500 rounded-2xl group">
    <div className="absolute inset-0 bg-gradient-to-br from-indigo-50/30 via-transparent to-emerald-50/30 opacity-0 group-hover:opacity-100 transition-opacity duration-500" />
    <CardHeader className="pb-3 pt-5 px-6 border-b border-slate-100/50">
      <CardTitle className="text-xs font-bold text-slate-500 uppercase tracking-widest flex items-center gap-2">
        <Activity className="w-4 h-4 text-indigo-400" />
        {title}
      </CardTitle>
    </CardHeader>
    <CardContent className="p-0">
      <div className="grid grid-cols-2 divide-x divide-slate-100/50 relative z-10">
        <div className="p-5 flex flex-col justify-center hover:bg-slate-50/50 transition-colors">
          <span className="text-[10px] font-bold text-slate-400 mb-2 flex items-center gap-1.5 uppercase tracking-widest">
            <ArrowDownRight className="w-3.5 h-3.5 text-emerald-500" /> Payin Vol
          </span>
          <span className="text-lg font-black text-slate-800 tracking-tight">{formatCurrency(data.payin)}</span>
        </div>
        <div className="p-5 flex flex-col justify-center hover:bg-slate-50/50 transition-colors">
          <span className="text-[10px] font-bold text-slate-400 mb-2 flex items-center gap-1.5 uppercase tracking-widest">
            <ArrowUpRight className="w-3.5 h-3.5 text-indigo-500" /> Payout Vol
          </span>
          <span className="text-lg font-black text-slate-800 tracking-tight">{formatCurrency(data.payout)}</span>
        </div>
      </div>
    </CardContent>
  </Card>
)

const DetailedStatCard = ({ title, mainValue, icon: Icon, details, trend, colorClass, bgClass, glowClass }) => (
  <Card className="relative overflow-hidden bg-white/90 backdrop-blur-2xl border border-slate-200/50 shadow-[0_8px_30px_rgb(0,0,0,0.04)] hover:-translate-y-1 hover:shadow-[0_20px_40px_rgb(0,0,0,0.08)] transition-all duration-500 rounded-3xl group">
    <div className={`absolute -right-10 -top-10 w-40 h-40 rounded-full ${glowClass} opacity-10 group-hover:scale-150 transition-transform duration-700 blur-3xl`} />
    <CardContent className="p-6 relative z-10 flex flex-col h-full justify-between">
      <div>
        <div className="flex justify-between items-start mb-5">
          <div className={`p-3 rounded-2xl ${bgClass} text-white shadow-lg ring-4 ring-white/50`}>
            <Icon className="w-6 h-6" />
          </div>
          {trend && (
            <span className={`inline-flex items-center gap-1 px-3 py-1 rounded-full text-xs font-bold tracking-wide ${trend === 'up' ? 'bg-emerald-100/80 text-emerald-700' : 'bg-rose-100/80 text-rose-700'}`}>
              {trend === 'up' ? <TrendingUp className="w-3.5 h-3.5" /> : <TrendingDown className="w-3.5 h-3.5" />}
              LIVE
            </span>
          )}
        </div>
        <h3 className="text-xs font-bold text-slate-400 uppercase tracking-widest mb-1">{title}</h3>
        <div className="text-3xl font-black text-slate-900 tracking-tighter mb-4">{mainValue}</div>
      </div>
      
      <div className="space-y-2.5 pt-3 border-t border-slate-100/80 mt-1">
        {details.map((detail, idx) => (
          <div key={idx} className={`flex items-center justify-between text-sm ${detail.isTotal ? 'pt-2 border-t border-slate-100 font-bold' : 'font-medium'}`}>
            <span className={detail.isTotal ? 'text-slate-800' : 'text-slate-500'}>{detail.label}</span>
            <span className={detail.isTotal ? colorClass : (detail.isNegative ? 'text-rose-500' : (detail.isFee ? 'text-slate-400' : 'text-slate-700'))}>
              {detail.value}
            </span>
          </div>
        ))}
      </div>
    </CardContent>
  </Card>
)

const StatCard = ({ title, value, icon: Icon, subtext, subValue, trend, colorClass, bgClass, glowClass }) => (
  <Card className="relative overflow-hidden bg-white/90 backdrop-blur-2xl border border-slate-200/50 shadow-[0_8px_30px_rgb(0,0,0,0.04)] hover:-translate-y-1 hover:shadow-[0_20px_40px_rgb(0,0,0,0.08)] transition-all duration-500 rounded-3xl group">
    <div className={`absolute -right-10 -top-10 w-40 h-40 rounded-full ${glowClass} opacity-10 group-hover:scale-150 transition-transform duration-700 blur-3xl`} />
    <CardContent className="p-6 relative z-10 flex flex-col h-full justify-between">
      <div>
        <div className="flex justify-between items-start mb-6">
          <div className={`p-3 rounded-2xl ${bgClass} text-white shadow-lg ring-4 ring-white/50`}>
            <Icon className="w-6 h-6" />
          </div>
          {trend && (
            <span className={`inline-flex items-center gap-1 px-3 py-1 rounded-full text-xs font-bold tracking-wide ${trend === 'up' ? 'bg-emerald-100/80 text-emerald-700' : 'bg-rose-100/80 text-rose-700'}`}>
              {trend === 'up' ? <TrendingUp className="w-3.5 h-3.5" /> : <TrendingDown className="w-3.5 h-3.5" />}
              LIVE
            </span>
          )}
        </div>
        <h3 className="text-xs font-bold text-slate-400 uppercase tracking-widest mb-2">{title}</h3>
        <div className="text-3xl font-black text-slate-900 tracking-tighter mb-4">{value}</div>
      </div>
      <div className="flex items-center justify-between pt-4 border-t border-slate-100/80 mt-2">
        <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">{subtext}</span>
        <span className={`text-sm font-bold ${colorClass}`}>{subValue}</span>
      </div>
    </CardContent>
  </Card>
)

export default function Dashboard() {
  const [loading, setLoading] = useState(true)
  const [walletData, setWalletData] = useState({
    balance: 0,
    netPayin: 0,
    grossPayin: 0,
    payinCharges: 0,
    totalPayout: 0,
    payoutCharges: 0,
    settled_balance: 0,
    unsettled_balance: 0
  })
  const [payinStats, setPayinStats] = useState({
    success: { count: 0, amount: 0 },
    pending: { count: 0, amount: 0 },
    failed: { count: 0, amount: 0 }
  })
  const [payoutStats, setPayoutStats] = useState({
    success: { count: 0, amount: 0 },
    pending: { count: 0, amount: 0 },
    failed: { count: 0, amount: 0 },
    queued: { count: 0, amount: 0 }
  })
  const [timeRangeData, setTimeRangeData] = useState({
    today: { payin: 0, payout: 0 },
    yesterday: { payin: 0, payout: 0 },
    last7days: { payin: 0, payout: 0 },
    last30days: { payin: 0, payout: 0 },
  })

  useEffect(() => {
    loadDashboardData()
  }, [])

  const loadDashboardData = async () => {
    try {
      setLoading(true)
      
      const [walletResponse, payinStatsResponse, payoutStatsResponse] = await Promise.all([
        clientAPI.getWalletOverview(),
        clientAPI.getPayinStats(),
        clientAPI.getPayoutStats()
      ])
      
      if (walletResponse.success && walletResponse.data) {
        setWalletData({
          balance: walletResponse.data.balance || 0,
          netPayin: walletResponse.data.payin_amount || 0,
          grossPayin: walletResponse.data.gross_payin || 0,
          payinCharges: walletResponse.data.payin_charges || 0,
          totalPayout: walletResponse.data.total_settlements || 0,
          payoutCharges: walletResponse.data.payout_charges || 0,
          settled_balance: walletResponse.data.settled_balance || 0,
          unsettled_balance: walletResponse.data.unsettled_balance || 0
        })
      }
      
      if (payinStatsResponse.success) {
        setPayinStats(payinStatsResponse.stats || {
          success: { count: 0, amount: 0 },
          pending: { count: 0, amount: 0 },
          failed: { count: 0, amount: 0 }
        })
        
        if (payinStatsResponse.timeRanges) {
          setTimeRangeData(prev => ({
            ...prev,
            today: { ...prev.today, payin: payinStatsResponse.timeRanges.today.payin },
            yesterday: { ...prev.yesterday, payin: payinStatsResponse.timeRanges.yesterday.payin },
            last7days: { ...prev.last7days, payin: payinStatsResponse.timeRanges.last7days.payin },
            last30days: { ...prev.last30days, payin: payinStatsResponse.timeRanges.last30days.payin },
          }))
        }
      }
      
      if (payoutStatsResponse.success) {
        setPayoutStats(payoutStatsResponse.stats || {
          success: { count: 0, amount: 0 },
          pending: { count: 0, amount: 0 },
          failed: { count: 0, amount: 0 },
          queued: { count: 0, amount: 0 }
        })
        
        if (payoutStatsResponse.timeRanges) {
          setTimeRangeData(prev => ({
            ...prev,
            today: { ...prev.today, payout: payoutStatsResponse.timeRanges.today.payout },
            yesterday: { ...prev.yesterday, payout: payoutStatsResponse.timeRanges.yesterday.payout },
            last7days: { ...prev.last7days, payout: payoutStatsResponse.timeRanges.last7days.payout },
            last30days: { ...prev.last30days, payout: payoutStatsResponse.timeRanges.last30days.payout },
          }))
        }
      }
    } catch (error) {
      toast.error('Failed to load dashboard data')
      console.error('Dashboard data error:', error)
    } finally {
      setLoading(false)
    }
  }

  if (loading) {
    return (
      <div className="flex items-center justify-center min-h-[70vh]">
        <div className="flex flex-col items-center gap-4">
          <div className="w-12 h-12 border-4 border-indigo-200 border-t-indigo-600 rounded-full animate-spin"></div>
          <p className="text-sm font-bold text-slate-500 tracking-widest uppercase">Syncing Workspace...</p>
        </div>
      </div>
    )
  }

  return (
    <div className="space-y-8 max-w-[1400px] mx-auto pb-12 font-sans selection:bg-indigo-100 selection:text-indigo-900">
      
      {/* Header Section */}
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-6 pb-2 border-b border-slate-200/60">
        <div>
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-slate-100 text-slate-600 text-xs font-bold tracking-widest uppercase mb-3">
            <ShieldCheck className="w-3.5 h-3.5 text-indigo-500" /> Secure Session
          </div>
          <h1 className="text-3xl md:text-4xl font-black text-slate-900 tracking-tight">
            Financial <span className="text-transparent bg-clip-text bg-gradient-to-r from-indigo-600 to-violet-500">Overview</span>
          </h1>
          <p className="text-slate-500 mt-2 font-medium">Real-time insights and portfolio metrics.</p>
        </div>
        <div className="flex items-center gap-3">
          <Link to="/fund-manager/settle">
            <Button className="bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-700 hover:to-indigo-700 text-white shadow-md rounded-xl px-5 font-bold tracking-wide transition-all active:scale-95">
              <ArrowLeftRight className="h-4 w-4 mr-2" />
              IMPS Payout
            </Button>
          </Link>
          <Button 
            onClick={loadDashboardData} 
            className="bg-slate-900 hover:bg-slate-800 text-white shadow-lg shadow-slate-900/20 rounded-xl px-6 font-bold tracking-wide transition-all active:scale-95"
          >
            <RefreshCw className="h-4 w-4 mr-2" />
            Synchronize
          </Button>
        </div>
      </div>

      {/* Primary 4-Card Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6">
        <DetailedStatCard 
          title="Net Payin Volume" 
          mainValue={formatCurrency(walletData.netPayin)}
          icon={ArrowDownRight}
          trend="up"
          bgClass="bg-gradient-to-br from-emerald-400 to-emerald-600"
          glowClass="bg-emerald-500"
          colorClass="text-emerald-600"
          details={[
            { label: 'Gross Collection', value: formatCurrency(walletData.grossPayin) },
            { label: 'Processing Fees', value: `- ${formatCurrency(walletData.payinCharges)}`, isNegative: true, isFee: true },
            { label: 'Net Settled', value: formatCurrency(walletData.netPayin), isTotal: true }
          ]}
        />
        <DetailedStatCard 
          title="Net Payout Volume" 
          mainValue={formatCurrency(walletData.totalPayout)}
          icon={ArrowUpRight}
          trend="up"
          bgClass="bg-gradient-to-br from-indigo-400 to-indigo-600"
          glowClass="bg-indigo-500"
          colorClass="text-indigo-600"
          details={[
            { label: 'Disbursed Amount', value: formatCurrency(walletData.totalPayout) },
            { label: 'Transfer Fees', value: `+ ${formatCurrency(walletData.payoutCharges || 0)}`, isFee: true },
            { label: 'Total Deducted', value: formatCurrency(walletData.totalPayout + (walletData.payoutCharges || 0)), isTotal: true }
          ]}
        />
        <StatCard 
          title="Settled Balance" 
          value={formatCurrency(walletData.settled_balance)}
          icon={Wallet}
          bgClass="bg-gradient-to-br from-violet-400 to-violet-600"
          glowClass="bg-violet-500"
          colorClass="text-violet-600"
          subtext="Status"
          subValue="Available for Payout"
        />
        <StatCard 
          title="Unsettled Balance" 
          value={formatCurrency(walletData.unsettled_balance)}
          icon={Clock}
          bgClass="bg-gradient-to-br from-amber-400 to-amber-600"
          glowClass="bg-amber-500"
          colorClass="text-amber-600"
          subtext="Status"
          subValue="Pending Clearance"
        />
      </div>

      {/* Time Range Stats Grid */}
      <div className="pt-2">
        <h3 className="text-sm font-bold text-slate-800 uppercase tracking-widest mb-4 flex items-center gap-2">
          <BarChart3 className="w-5 h-5 text-slate-400" /> Performance Timeline
        </h3>
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-6">
          <TimeRangeStats title="Today's Flow" data={timeRangeData.today} />
          <TimeRangeStats title="Yesterday's Flow" data={timeRangeData.yesterday} />
          <TimeRangeStats title="Last 7 Days" data={timeRangeData.last7days} />
          <TimeRangeStats title="Last 30 Days" data={timeRangeData.last30days} />
        </div>
      </div>

      {/* Advanced Tabs Section */}
      <div className="pt-6">
        <Tabs defaultValue="payin" className="w-full">
          <div className="flex flex-col md:flex-row md:items-center justify-between mb-6 gap-4">
            <h3 className="text-sm font-bold text-slate-800 uppercase tracking-widest flex items-center gap-2">
              <CreditCard className="w-5 h-5 text-slate-400" /> Transaction Analysis
            </h3>
            <TabsList className="grid grid-cols-2 w-full md:w-[400px] bg-slate-100/80 p-1.5 rounded-xl h-14 backdrop-blur-md">
              <TabsTrigger value="payin" className="rounded-lg data-[state=active]:bg-white data-[state=active]:text-indigo-700 data-[state=active]:shadow-sm font-bold tracking-wide transition-all text-sm h-full text-slate-500">Payin Metrics</TabsTrigger>
              <TabsTrigger value="payout" className="rounded-lg data-[state=active]:bg-white data-[state=active]:text-emerald-700 data-[state=active]:shadow-sm font-bold tracking-wide transition-all text-sm h-full text-slate-500">Payout Metrics</TabsTrigger>
            </TabsList>
          </div>
          
          <TabsContent value="payin" className="animate-in fade-in slide-in-from-bottom-4 duration-500">
            <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
              {[
                { label: 'Successful', count: payinStats.success.count, amount: payinStats.success.amount, color: 'emerald', icon: CheckCircle2 },
                { label: 'Pending', count: payinStats.pending.count, amount: payinStats.pending.amount, color: 'amber', icon: Clock },
                { label: 'Failed', count: payinStats.failed.count, amount: payinStats.failed.amount, color: 'rose', icon: XCircle }
              ].map((stat, i) => (
                <div key={i} className="relative p-6 bg-white border border-slate-200/60 rounded-3xl shadow-[0_8px_30px_rgb(0,0,0,0.03)] hover:shadow-lg transition-all duration-300 group overflow-hidden">
                  <div className={`absolute top-0 right-0 w-24 h-24 bg-${stat.color}-50 rounded-bl-[100px] -z-10 group-hover:scale-110 transition-transform duration-500`} />
                  <div className="flex items-center gap-3 mb-6">
                    <div className={`p-2.5 bg-${stat.color}-100/50 rounded-xl ring-1 ring-${stat.color}-100`}>
                      <stat.icon className={`h-5 w-5 text-${stat.color}-600`} />
                    </div>
                    <p className="text-sm font-bold text-slate-700 uppercase tracking-wider">{stat.label} Payins</p>
                  </div>
                  <div className="flex items-end gap-3 mb-2">
                    <p className="text-4xl font-black text-slate-900 tracking-tighter">{stat.count}</p>
                    <p className="text-sm font-semibold text-slate-400 mb-1.5 tracking-wide">TXNs</p>
                  </div>
                  <div className="border-t border-slate-100 pt-4 mt-6 flex items-center justify-between">
                    <span className="text-slate-400 text-xs font-bold uppercase tracking-widest">Total Volume</span>
                    <span className="font-black text-slate-800 text-lg">{formatCurrency(stat.amount)}</span>
                  </div>
                </div>
              ))}
            </div>
          </TabsContent>

          <TabsContent value="payout" className="animate-in fade-in slide-in-from-bottom-4 duration-500">
            <div className="grid grid-cols-1 md:grid-cols-4 gap-6">
              {[
                { label: 'Successful', count: payoutStats.success.count, amount: payoutStats.success.amount, color: 'emerald', icon: CheckCircle2 },
                { label: 'Queued', count: payoutStats.queued.count, amount: payoutStats.queued.amount, color: 'indigo', icon: Activity },
                { label: 'Pending', count: payoutStats.pending.count, amount: payoutStats.pending.amount, color: 'amber', icon: Clock },
                { label: 'Failed', count: payoutStats.failed.count, amount: payoutStats.failed.amount, color: 'rose', icon: XCircle }
              ].map((stat, i) => (
                <div key={i} className="relative p-6 bg-white border border-slate-200/60 rounded-3xl shadow-[0_8px_30px_rgb(0,0,0,0.03)] hover:shadow-lg transition-all duration-300 group overflow-hidden">
                  <div className={`absolute top-0 right-0 w-24 h-24 bg-${stat.color}-50 rounded-bl-[100px] -z-10 group-hover:scale-110 transition-transform duration-500`} />
                  <div className="flex items-center gap-3 mb-6">
                    <div className={`p-2.5 bg-${stat.color}-100/50 rounded-xl ring-1 ring-${stat.color}-100`}>
                      <stat.icon className={`h-5 w-5 text-${stat.color}-600`} />
                    </div>
                    <p className="text-sm font-bold text-slate-700 uppercase tracking-wider">{stat.label}</p>
                  </div>
                  <div className="flex items-end gap-3 mb-2">
                    <p className="text-3xl font-black text-slate-900 tracking-tighter">{stat.count}</p>
                    <p className="text-xs font-semibold text-slate-400 mb-1.5 tracking-wide">TXNs</p>
                  </div>
                  <div className="border-t border-slate-100 pt-4 mt-6 flex items-center justify-between">
                    <span className="text-slate-400 text-[10px] font-bold uppercase tracking-widest">Volume</span>
                    <span className="font-black text-slate-800">{formatCurrency(stat.amount)}</span>
                  </div>
                </div>
              ))}
            </div>
          </TabsContent>
        </Tabs>
      </div>
    </div>
  )
}


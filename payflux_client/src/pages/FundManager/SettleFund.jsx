import { useState, useEffect } from 'react'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Badge } from '@/components/ui/badge'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Eye, EyeOff, RefreshCw, Wallet, ArrowLeftRight, CheckCircle2, AlertCircle, Loader2, ShieldCheck } from 'lucide-react'
import { toast } from 'sonner'
import { clientAPI } from '@/api/client_api'
import { formatCurrency, formatDateTime } from '@/lib/utils'

const formatErrorMessage = (msg) => {
  if (!msg) return ''
  if (typeof msg === 'string') return msg
  if (typeof msg === 'object') {
    return msg.message || msg.debug || msg.code || JSON.stringify(msg)
  }
  return String(msg)
}

export default function SettleFund() {
  const [banks, setBanks] = useState([])
  const [loadingBanks, setLoadingBanks] = useState(true)
  const [walletBalance, setWalletBalance] = useState(0)
  const [transactions, setTransactions] = useState([])
  
  // Settle form states
  const [payoutMode, setPayoutMode] = useState('direct') // 'direct' or 'saved'
  const [selectedBank, setSelectedBank] = useState('')
  const [accountNo, setAccountNo] = useState('')
  const [ifscCode, setIfscCode] = useState('')
  const [accountHolderName, setAccountHolderName] = useState('')
  const [bankName, setBankName] = useState('')
  const [amount, setAmount] = useState('')
  const [tpin, setTpin] = useState('')
  const [showTpin, setShowTpin] = useState(false)
  const [loadingSettle, setLoadingSettle] = useState(false)

  // Verification state for Settle form
  const [isVerifying, setIsVerifying] = useState(false)
  const [verificationStatus, setVerificationStatus] = useState(null) // 'verified' | 'failed' | null
  const [verificationMessage, setVerificationMessage] = useState('')
  const [lastVerifiedKey, setLastVerifiedKey] = useState('')

  // Add Bank form states
  const [addAccountNo, setAddAccountNo] = useState('')
  const [addReAccountNo, setAddReAccountNo] = useState('')
  const [addIfscCode, setAddIfscCode] = useState('')
  const [addAccountHolderName, setAddAccountHolderName] = useState('')
  const [addBankName, setAddBankName] = useState('')
  const [addBranchName, setAddBranchName] = useState('')
  const [addBankTpin, setAddBankTpin] = useState('')
  const [showAddBankTpin, setShowAddBankTpin] = useState(false)
  const [loadingAddBank, setLoadingAddBank] = useState(false)
  const [isVerifyingAddBank, setIsVerifyingAddBank] = useState(false)
  const [addBankVerifyStatus, setAddBankVerifyStatus] = useState(null)
  const [addBankVerifyMessage, setAddBankVerifyMessage] = useState('')
  const [lastAddVerifiedKey, setLastAddVerifiedKey] = useState('')

  useEffect(() => {
    fetchBanks()
    fetchWalletBalance()
    fetchTransactions()
  }, [])

  // Auto-verify beneficiary when account number (>= 6) and IFSC (== 11) are entered in Settle tab
  useEffect(() => {
    if (payoutMode !== 'direct') return

    const cleanAcc = (accountNo || '').trim()
    const cleanIfsc = (ifscCode || '').trim().toUpperCase()

    if (cleanAcc.length >= 6 && cleanIfsc.length === 11) {
      const verifyKey = `${cleanAcc}_${cleanIfsc}`
      if (verifyKey !== lastVerifiedKey) {
        const timer = setTimeout(() => {
          verifyBeneficiaryAccount(cleanAcc, cleanIfsc)
        }, 500)
        return () => clearTimeout(timer)
      }
    }
  }, [accountNo, ifscCode, payoutMode])

  // Auto-verify for Add Bank tab
  useEffect(() => {
    const cleanAcc = (addAccountNo || '').trim()
    const cleanIfsc = (addIfscCode || '').trim().toUpperCase()

    if (cleanAcc.length >= 6 && cleanIfsc.length === 11) {
      const verifyKey = `${cleanAcc}_${cleanIfsc}`
      if (verifyKey !== lastAddVerifiedKey) {
        const timer = setTimeout(() => {
          verifyAddBankBeneficiary(cleanAcc, cleanIfsc)
        }, 500)
        return () => clearTimeout(timer)
      }
    }
  }, [addAccountNo, addIfscCode])

  const verifyBeneficiaryAccount = async (accNum = accountNo, ifsc = ifscCode) => {
    const cleanAcc = (accNum || '').trim()
    const cleanIfsc = (ifsc || '').trim().toUpperCase()

    if (!cleanAcc || cleanAcc.length < 6) {
      toast.error('Please enter a valid bank account number (at least 6 digits)')
      return
    }
    if (!cleanIfsc || cleanIfsc.length !== 11) {
      toast.error('Please enter a valid 11-character IFSC code')
      return
    }

    const verifyKey = `${cleanAcc}_${cleanIfsc}`
    setLastVerifiedKey(verifyKey)
    setIsVerifying(true)
    setVerificationStatus(null)
    setVerificationMessage('')

    try {
      const response = await clientAPI.verifyBeneficiaryAccount(cleanAcc, cleanIfsc)
      if (response && response.success && response.data) {
        const holder = response.data.account_holder || ''
        const bName = response.data.bank_name || ''
        if (holder) setAccountHolderName(holder)
        if (bName) setBankName(bName)

        setVerificationStatus('verified')
        setVerificationMessage(`Beneficiary: ${holder || 'Verified'}${bName ? ` • ${bName}` : ''}`)
        toast.success(`Account verified! Beneficiary: ${holder || 'Valid'}`)
      } else {
        const msg = formatErrorMessage(response?.message || 'Could not auto-fetch name from bank')
        setVerificationStatus('failed')
        setVerificationMessage(msg)
        toast.info('Could not auto-fetch beneficiary name. Please enter Name and Bank Name manually.')
      }
    } catch (error) {
      console.error('Account verification error:', error)
      setVerificationStatus('failed')
      setVerificationMessage(formatErrorMessage(error?.message || 'Verification request failed'))
      toast.info('Could not auto-fetch beneficiary name. Please enter Name and Bank Name manually.')
    } finally {
      setIsVerifying(false)
    }
  }

  const verifyAddBankBeneficiary = async (accNum = addAccountNo, ifsc = addIfscCode) => {
    const cleanAcc = (accNum || '').trim()
    const cleanIfsc = (ifsc || '').trim().toUpperCase()

    if (!cleanAcc || cleanAcc.length < 6 || cleanIfsc.length !== 11) return

    const verifyKey = `${cleanAcc}_${cleanIfsc}`
    setLastAddVerifiedKey(verifyKey)
    setIsVerifyingAddBank(true)
    setAddBankVerifyStatus(null)
    setAddBankVerifyMessage('')

    try {
      const response = await clientAPI.verifyBeneficiaryAccount(cleanAcc, cleanIfsc)
      if (response && response.success && response.data) {
        const holder = response.data.account_holder || ''
        const bName = response.data.bank_name || ''
        if (holder) setAddAccountHolderName(holder)
        if (bName) setAddBankName(bName)

        setAddBankVerifyStatus('verified')
        setAddBankVerifyMessage(`Beneficiary: ${holder || 'Verified'}${bName ? ` • ${bName}` : ''}`)
        toast.success(`Account verified! Beneficiary: ${holder || 'Valid'}`)
      } else {
        const msg = formatErrorMessage(response?.message || 'Could not auto-fetch name')
        setAddBankVerifyStatus('failed')
        setAddBankVerifyMessage(msg)
        toast.info('Could not auto-fetch name. Please enter Name and Bank Name manually.')
      }
    } catch (error) {
      setAddBankVerifyStatus('failed')
      setAddBankVerifyMessage(formatErrorMessage(error?.message || 'Verification failed'))
    } finally {
      setIsVerifyingAddBank(false)
    }
  }

  const fetchBanks = async () => {
    try {
      setLoadingBanks(true)
      const response = await clientAPI.getMerchantBanks()
      if (response.success) {
        const bankList = response.banks || response.data || []
        const activeBanks = bankList.filter(bank => bank.is_active)
        setBanks(activeBanks)
      } else {
        toast.error('Failed to load bank accounts')
      }
    } catch (error) {
      console.error('Error fetching banks:', error)
      toast.error('Failed to load bank accounts')
    } finally {
      setLoadingBanks(false)
    }
  }

  const fetchWalletBalance = async () => {
    try {
      const response = await clientAPI.getWalletOverview()
      if (response.success) {
        setWalletBalance(response.data.balance || 0)
      }
    } catch (error) {
      console.error('Error fetching wallet balance:', error)
    }
  }

  const fetchTransactions = async () => {
    try {
      const response = await clientAPI.getClientWalletStatement()
      if (response.success) {
        setTransactions(response.data || [])
      }
    } catch (error) {
      console.error('Error fetching transactions:', error)
    }
  }

  const handleSettle = async (e) => {
    e.preventDefault()

    if (payoutMode === 'saved') {
      if (!selectedBank) return toast.error('Please select a bank account')
    } else {
      if (!accountNo || accountNo.length < 6) return toast.error('Please enter a valid bank account number')
      if (!ifscCode || ifscCode.length !== 11) return toast.error('Please enter a valid 11-character IFSC code')
      if (!accountHolderName) return toast.error('Please enter account holder name')
      if (!bankName) return toast.error('Please enter bank name')
    }

    if (!amount || parseFloat(amount) <= 0) return toast.error('Please enter a valid amount')
    if (parseFloat(amount) > walletBalance) return toast.error('Insufficient balance in wallet')
    if (!tpin || tpin.length !== 6) return toast.error('Please enter a valid 6-digit TPIN')

    setLoadingSettle(true)
    try {
      const payload = {
        amount: parseFloat(amount),
        tpin: tpin
      }

      if (payoutMode === 'saved') {
        payload.bank_id = selectedBank
      } else {
        payload.account_number = accountNo.trim()
        payload.ifsc_code = ifscCode.trim().toUpperCase()
        payload.account_holder_name = accountHolderName.trim()
        payload.bank_name = bankName.trim()
      }

      const response = await clientAPI.settleFund(payload)
      if (response.success) {
        const chargeInfo = response.charges 
          ? ` Charges: ₹${response.charges}, Amount to Bank: ₹${response.net_amount || response.amount_to_bank}` 
          : ''
        toast.success(`Settlement initiated successfully!${chargeInfo}`)
        handleResetSettle()
        fetchWalletBalance()
        fetchTransactions()
      } else {
        toast.error(response.message || 'Settlement failed')
      }
    } catch (error) {
      toast.error(error.message || 'An error occurred during payout')
    } finally {
      setLoadingSettle(false)
    }
  }

  const handleAddBank = async (e) => {
    e.preventDefault()
    
    if (!addAccountNo) return toast.error('Please enter account number')
    if (addAccountNo !== addReAccountNo) return toast.error('Account numbers do not match')
    if (!addIfscCode) return toast.error('Please enter IFSC code')
    if (!addBankName) return toast.error('Please enter bank name')
    if (!addAccountHolderName) return toast.error('Please enter account holder name')
    if (!addBranchName) return toast.error('Please enter branch name')
    if (!addBankTpin || addBankTpin.length !== 6) return toast.error('Please enter valid 6-digit TPIN')
    
    setLoadingAddBank(true)
    try {
      const response = await clientAPI.addBank({
        bankName: addBankName,
        accountNumber: addAccountNo,
        reAccountNumber: addReAccountNo,
        ifscCode: addIfscCode,
        branchName: addBranchName,
        accountHolderName: addAccountHolderName,
        tpin: addBankTpin
      })
      
      if (response.success) {
        toast.success('Bank account added successfully!')
        handleResetAddBank()
        fetchBanks()
      } else {
        toast.error(response.message || 'Failed to add bank account')
      }
    } catch (error) {
      toast.error(error.message || 'Failed to add bank account')
    } finally {
      setLoadingAddBank(false)
    }
  }

  const handleResetSettle = () => {
    setSelectedBank('')
    setAccountNo('')
    setIfscCode('')
    setAccountHolderName('')
    setBankName('')
    setAmount('')
    setTpin('')
    setVerificationStatus(null)
    setVerificationMessage('')
    setLastVerifiedKey('')
  }

  const handleResetAddBank = () => {
    setAddAccountNo('')
    setAddReAccountNo('')
    setAddIfscCode('')
    setAddBankName('')
    setAddBranchName('')
    setAddAccountHolderName('')
    setAddBankTpin('')
    setAddBankVerifyStatus(null)
    setAddBankVerifyMessage('')
    setLastAddVerifiedKey('')
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-3">
        <ArrowLeftRight className="h-8 w-8 text-orange-400" />
        <h1 className="text-3xl font-bold">IMPS Payout</h1>
      </div>

      {/* Wallet Balance Card */}
      <Card className="bg-gradient-to-br from-green-500 to-green-600 text-white shadow-md">
        <CardContent className="pt-6">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-green-100 text-sm mb-1 font-medium">Available Wallet Balance</p>
              <p className="text-3xl font-bold">₹{walletBalance.toLocaleString()}</p>
            </div>
            <div className="bg-white/20 border border-white/30 p-3 rounded-full">
              <Wallet className="h-8 w-8" />
            </div>
          </div>
        </CardContent>
      </Card>

      <Tabs defaultValue="settle" className="w-full">
        <TabsList className="grid w-full max-w-md grid-cols-2">
          <TabsTrigger value="settle">Settle Fund (IMPS Payout)</TabsTrigger>
          <TabsTrigger value="add-bank">Add New Bank</TabsTrigger>
        </TabsList>
        
        {/* Settle Fund Tab */}
        <TabsContent value="settle" className="mt-6">
          <Card className="border border-slate-200 shadow-sm">
            <CardHeader className="pb-4">
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                <CardTitle className="text-xl">IMPS Payout to Bank Account</CardTitle>
                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant={payoutMode === 'direct' ? 'default' : 'outline'}
                    className={payoutMode === 'direct' ? 'bg-orange-600 hover:bg-orange-700 text-white text-xs' : 'text-xs'}
                    onClick={() => {
                      setPayoutMode('direct')
                      setSelectedBank('')
                    }}
                  >
                    Direct IMPS Transfer
                  </Button>
                  {banks.length > 0 && (
                    <Button
                      type="button"
                      size="sm"
                      variant={payoutMode === 'saved' ? 'default' : 'outline'}
                      className={payoutMode === 'saved' ? 'bg-orange-600 hover:bg-orange-700 text-white text-xs' : 'text-xs'}
                      onClick={() => setPayoutMode('saved')}
                    >
                      Saved Banks ({banks.length})
                    </Button>
                  )}
                </div>
              </div>
            </CardHeader>
            <CardContent>
              <form onSubmit={handleSettle} className="space-y-6">
                {payoutMode === 'saved' ? (
                  <div>
                    <Label className="text-base font-medium mb-2 block">Select Saved Bank Account *</Label>
                    {loadingBanks ? (
                      <div className="flex h-12 w-full rounded-md border border-slate-200 bg-slate-50 px-4 py-2 text-base items-center text-slate-500">
                        Loading banks...
                      </div>
                    ) : banks.length === 0 ? (
                      <div className="flex h-12 w-full rounded-md border border-slate-200 bg-slate-50 px-4 py-2 text-base items-center text-slate-500">
                        No bank accounts found. Switch to Direct IMPS Transfer or add a bank.
                      </div>
                    ) : (
                      <select
                        value={selectedBank}
                        onChange={(e) => setSelectedBank(e.target.value)}
                        className="flex h-12 w-full rounded-md border border-slate-200 bg-white px-4 py-2 text-base shadow-sm focus:outline-none focus:ring-2 focus:ring-orange-500 focus:border-orange-500 text-slate-800"
                        required
                      >
                        <option value="">-- Select Bank Account --</option>
                        {banks.map((bank) => (
                          <option key={bank.id} value={bank.id}>
                            {bank.bank_name} - {bank.account_holder_name} - ****{bank.account_number.slice(-4)}
                          </option>
                        ))}
                      </select>
                    )}
                  </div>
                ) : (
                  <>
                    {/* Step 1 & 2: Account Number then IFSC Code */}
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                      <div>
                        <Label className="text-base font-medium mb-2 block">
                          Bank Account Number *
                        </Label>
                        <Input
                          type="text"
                          placeholder="Enter beneficiary account number"
                          value={accountNo}
                          onChange={(e) => {
                            setAccountNo(e.target.value.replace(/\D/g, ''))
                            if (verificationStatus) {
                              setVerificationStatus(null)
                              setVerificationMessage('')
                            }
                          }}
                          className="h-12 text-base font-mono"
                          required
                          maxLength="22"
                          disabled={loadingSettle}
                        />
                        <p className="text-xs text-slate-500 mt-1">Enter 6 to 22 digit bank account number</p>
                      </div>

                      <div>
                        <div className="flex items-center justify-between mb-2">
                          <Label className="text-base font-medium">IFSC Code *</Label>
                          {accountNo.length >= 6 && ifscCode.length === 11 && (
                            <button
                              type="button"
                              onClick={() => verifyBeneficiaryAccount(accountNo, ifscCode)}
                              disabled={isVerifying || loadingSettle}
                              className="text-xs text-orange-600 hover:text-orange-700 font-medium flex items-center gap-1 disabled:opacity-50"
                            >
                              {isVerifying ? (
                                <>
                                  <Loader2 className="h-3 w-3 animate-spin" /> Verifying...
                                </>
                              ) : (
                                <>
                                  <ShieldCheck className="h-3.5 w-3.5" /> Re-verify
                                </>
                              )}
                            </button>
                          )}
                        </div>
                        <div className="relative">
                          <Input
                            type="text"
                            placeholder="e.g. HDFC0001234"
                            value={ifscCode}
                            onChange={(e) => {
                              setIfscCode(e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 11))
                              if (verificationStatus) {
                                setVerificationStatus(null)
                                setVerificationMessage('')
                              }
                            }}
                            className="h-12 text-base font-mono uppercase pr-10"
                            required
                            maxLength="11"
                            disabled={loadingSettle}
                          />
                          {isVerifying && (
                            <div className="absolute right-3 top-1/2 -translate-y-1/2 text-orange-600">
                              <Loader2 className="h-5 w-5 animate-spin" />
                            </div>
                          )}
                        </div>
                        <p className="text-xs text-slate-500 mt-1">11-character bank IFSC code</p>
                      </div>
                    </div>

                    {/* Verification Status Notification */}
                    {isVerifying && (
                      <div className="p-3 bg-blue-50 border border-blue-200 rounded-lg text-blue-800 text-sm flex items-center gap-2">
                        <Loader2 className="h-4 w-4 animate-spin text-blue-600 flex-shrink-0" />
                        <span>Verifying beneficiary account details via penny drop verification...</span>
                      </div>
                    )}

                    {verificationStatus === 'verified' && (
                      <div className="p-3 bg-emerald-50 border border-emerald-200 rounded-lg text-emerald-800 text-sm flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <CheckCircle2 className="h-4 w-4 text-emerald-600 flex-shrink-0" />
                          <span>
                            <strong>Beneficiary Name:</strong> {accountHolderName || 'Verified'}
                            {bankName ? ` • ${bankName}` : ''}
                          </span>
                        </div>
                        <Badge className="bg-emerald-600 text-white hover:bg-emerald-600 text-xs font-semibold">
                          Verified
                        </Badge>
                      </div>
                    )}

                    {verificationStatus === 'failed' && (
                      <div className="p-3 bg-amber-50 border border-amber-200 rounded-lg text-amber-900 text-sm flex items-start gap-2">
                        <AlertCircle className="h-5 w-5 text-amber-600 flex-shrink-0 mt-0.5" />
                        <div>
                          <p className="font-semibold">Could not auto-fetch name ({formatErrorMessage(verificationMessage) || 'Verification failed'})</p>
                          <p className="text-xs text-amber-700 mt-0.5">
                            Please enter the Account Holder Name and Bank Name manually in the boxes below, and proceed with payout.
                          </p>
                        </div>
                      </div>
                    )}

                    {/* Step 3 & 4: Autofetched / Editable Account Holder Name and Bank Name */}
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                      <div>
                        <div className="flex items-center justify-between mb-2">
                          <Label className="text-base font-medium">Account Holder Name *</Label>
                          {verificationStatus === 'verified' && (
                            <span className="text-xs text-emerald-600 font-medium flex items-center gap-1">
                              <CheckCircle2 className="h-3 w-3" /> Auto-fetched
                            </span>
                          )}
                        </div>
                        <Input
                          type="text"
                          placeholder="Beneficiary / Account Holder Name"
                          value={accountHolderName}
                          onChange={(e) => setAccountHolderName(e.target.value)}
                          className={`h-12 text-base ${verificationStatus === 'verified' ? 'bg-emerald-50/40 border-emerald-300' : ''}`}
                          required
                          disabled={loadingSettle}
                        />
                      </div>

                      <div>
                        <div className="flex items-center justify-between mb-2">
                          <Label className="text-base font-medium">Bank Name *</Label>
                          {verificationStatus === 'verified' && (
                            <span className="text-xs text-emerald-600 font-medium flex items-center gap-1">
                              <CheckCircle2 className="h-3 w-3" /> Auto-fetched
                            </span>
                          )}
                        </div>
                        <Input
                          type="text"
                          placeholder="Bank Name (e.g. HDFC Bank, ICICI Bank)"
                          value={bankName}
                          onChange={(e) => setBankName(e.target.value)}
                          className={`h-12 text-base ${verificationStatus === 'verified' ? 'bg-emerald-50/40 border-emerald-300' : ''}`}
                          required
                          disabled={loadingSettle}
                        />
                      </div>
                    </div>
                  </>
                )}

                {/* Amount and TPIN */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                  <div>
                    <Label className="text-base font-medium mb-2 block">Amount (₹) *</Label>
                    <Input
                      type="number"
                      placeholder="Enter amount to transfer"
                      value={amount}
                      onChange={(e) => setAmount(e.target.value)}
                      className="h-12 text-base"
                      required
                      min="1"
                      step="0.01"
                      max={walletBalance}
                      disabled={loadingSettle}
                    />
                    <p className="text-xs text-slate-500 mt-1">Available: ₹{walletBalance.toLocaleString()}</p>
                  </div>

                  <div>
                    <Label className="text-base font-medium mb-2 block">6-Digit TPIN *</Label>
                    <div className="relative">
                      <Input
                        type={showTpin ? 'text' : 'password'}
                        placeholder="Enter 6-digit TPIN"
                        value={tpin}
                        onChange={(e) => setTpin(e.target.value.replace(/\D/g, '').slice(0, 6))}
                        className="h-12 text-base pr-12 font-mono"
                        required
                        maxLength="6"
                        pattern="[0-9]{6}"
                        disabled={loadingSettle}
                      />
                      <button
                        type="button"
                        onClick={() => setShowTpin(!showTpin)}
                        className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-700"
                      >
                        {showTpin ? <EyeOff className="h-5 w-5" /> : <Eye className="h-5 w-5" />}
                      </button>
                    </div>
                  </div>
                </div>

                <div className="flex gap-4 pt-2">
                  <Button
                    type="submit"
                    disabled={loadingSettle || isVerifying}
                    className="bg-gradient-to-r from-orange-600 to-orange-700 hover:from-orange-700 hover:to-orange-800 text-white px-8 h-12 text-base font-medium"
                  >
                    {loadingSettle ? (
                      <>
                        <Loader2 className="h-5 w-5 animate-spin mr-2" /> Processing Payout...
                      </>
                    ) : (
                      'Do IMPS Payout'
                    )}
                  </Button>
                  <Button
                    type="button"
                    onClick={handleResetSettle}
                    variant="outline"
                    className="bg-gray-400 hover:bg-gray-500 text-white px-8 h-12 text-base border-0"
                    disabled={loadingSettle}
                  >
                    Reset
                  </Button>
                </div>
              </form>
            </CardContent>
          </Card>
        </TabsContent>

        {/* Add New Bank Tab */}
        <TabsContent value="add-bank" className="mt-6">
          <Card className="border border-slate-200 shadow-sm">
            <CardHeader>
              <CardTitle className="text-xl">Add New Bank Account</CardTitle>
            </CardHeader>
            <CardContent>
              <form onSubmit={handleAddBank} className="space-y-6">
                {/* Account Number & IFSC first */}
                <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
                  <div>
                    <Label className="text-base font-medium mb-2 block">Account No *</Label>
                    <Input
                      type="text"
                      placeholder="Enter Account No"
                      value={addAccountNo}
                      onChange={(e) => setAddAccountNo(e.target.value.replace(/\D/g, ''))}
                      className="h-12 text-base font-mono"
                      required
                      disabled={loadingAddBank}
                    />
                  </div>

                  <div>
                    <Label className="text-base font-medium mb-2 block">Re-Enter Account No *</Label>
                    <Input
                      type="text"
                      placeholder="Re-Enter Account No"
                      value={addReAccountNo}
                      onChange={(e) => setAddReAccountNo(e.target.value.replace(/\D/g, ''))}
                      className="h-12 text-base font-mono"
                      required
                      disabled={loadingAddBank}
                    />
                  </div>

                  <div>
                    <Label className="text-base font-medium mb-2 block">IFSC Code *</Label>
                    <div className="relative">
                      <Input
                        type="text"
                        placeholder="Enter IFSC Code"
                        value={addIfscCode}
                        onChange={(e) => setAddIfscCode(e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 11))}
                        className="h-12 text-base font-mono uppercase pr-10"
                        required
                        maxLength="11"
                        disabled={loadingAddBank}
                      />
                      {isVerifyingAddBank && (
                        <div className="absolute right-3 top-1/2 -translate-y-1/2 text-purple-600">
                          <Loader2 className="h-5 w-5 animate-spin" />
                        </div>
                      )}
                    </div>
                  </div>
                </div>

                {/* Add Bank Verification Banner */}
                {isVerifyingAddBank && (
                  <div className="p-3 bg-blue-50 border border-blue-200 rounded-lg text-blue-800 text-sm flex items-center gap-2">
                    <Loader2 className="h-4 w-4 animate-spin text-blue-600 flex-shrink-0" />
                    <span>Verifying account details via penny drop verification...</span>
                  </div>
                )}

                {addBankVerifyStatus === 'verified' && (
                  <div className="p-3 bg-emerald-50 border border-emerald-200 rounded-lg text-emerald-800 text-sm flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <CheckCircle2 className="h-4 w-4 text-emerald-600 flex-shrink-0" />
                      <span>
                        <strong>Beneficiary:</strong> {addAccountHolderName} • {addBankName}
                      </span>
                    </div>
                    <Badge className="bg-emerald-600 text-white hover:bg-emerald-600 text-xs">Verified</Badge>
                  </div>
                )}

                {addBankVerifyStatus === 'failed' && (
                  <div className="p-3 bg-amber-50 border border-amber-200 rounded-lg text-amber-900 text-sm flex items-start gap-2">
                    <AlertCircle className="h-5 w-5 text-amber-600 flex-shrink-0 mt-0.5" />
                    <div>
                      <p className="font-semibold">Could not auto-fetch name ({formatErrorMessage(addBankVerifyMessage) || 'Verification failed'})</p>
                      <p className="text-xs text-amber-700 mt-0.5">Please enter Bank Name and Account Holder Name manually below.</p>
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
                  <div>
                    <Label className="text-base font-medium mb-2 block">Account Holder Name *</Label>
                    <Input
                      type="text"
                      placeholder="Account Holder Name"
                      value={addAccountHolderName}
                      onChange={(e) => setAddAccountHolderName(e.target.value)}
                      className="h-12 text-base"
                      required
                      disabled={loadingAddBank}
                    />
                  </div>

                  <div>
                    <Label className="text-base font-medium mb-2 block">Bank Name *</Label>
                    <Input
                      type="text"
                      placeholder="Enter Bank Name"
                      value={addBankName}
                      onChange={(e) => setAddBankName(e.target.value)}
                      className="h-12 text-base"
                      required
                      disabled={loadingAddBank}
                    />
                  </div>

                  <div>
                    <Label className="text-base font-medium mb-2 block">Branch Name *</Label>
                    <Input
                      type="text"
                      placeholder="Branch Name"
                      value={addBranchName}
                      onChange={(e) => setAddBranchName(e.target.value)}
                      className="h-12 text-base"
                      required
                      disabled={loadingAddBank}
                    />
                  </div>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
                  <div>
                    <Label className="text-base font-medium mb-2 block">6-Digit TPIN *</Label>
                    <div className="relative">
                      <Input
                        type={showAddBankTpin ? 'text' : 'password'}
                        placeholder="TPIN"
                        value={addBankTpin}
                        onChange={(e) => setAddBankTpin(e.target.value.replace(/\D/g, '').slice(0, 6))}
                        className="h-12 text-base pr-12 font-mono"
                        required
                        maxLength="6"
                        disabled={loadingAddBank}
                      />
                      <button
                        type="button"
                        onClick={() => setShowAddBankTpin(!showAddBankTpin)}
                        className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-700"
                      >
                        {showAddBankTpin ? <EyeOff className="h-5 w-5" /> : <Eye className="h-5 w-5" />}
                      </button>
                    </div>
                  </div>
                </div>

                <div className="flex gap-4 pt-2">
                  <Button
                    type="submit"
                    className="bg-gradient-to-r from-purple-600 to-purple-700 hover:from-purple-700 hover:to-purple-800 text-white px-8 h-12 text-base font-medium"
                    disabled={loadingAddBank || isVerifyingAddBank}
                  >
                    {loadingAddBank ? (
                      <>
                        <Loader2 className="h-5 w-5 animate-spin mr-2" /> Submitting...
                      </>
                    ) : (
                      'Add Bank'
                    )}
                  </Button>
                  <Button
                    type="button"
                    onClick={handleResetAddBank}
                    variant="outline"
                    className="bg-gray-400 hover:bg-gray-500 text-white px-8 h-12 text-base border-0"
                    disabled={loadingAddBank}
                  >
                    Reset
                  </Button>
                </div>
              </form>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      {/* Transaction History */}
      <Card className="border border-slate-200 shadow-sm">
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle className="text-xl">Transaction History</CardTitle>
            <Button
              variant="ghost"
              size="sm"
              onClick={fetchTransactions}
              className="text-slate-600 hover:text-slate-900"
            >
              <RefreshCw className="h-4 w-4" />
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Transaction ID</TableHead>
                  <TableHead>Type</TableHead>
                  <TableHead>Amount</TableHead>
                  <TableHead>Balance Before</TableHead>
                  <TableHead>Balance After</TableHead>
                  <TableHead>Description</TableHead>
                  <TableHead>Date</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {transactions.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={7} className="text-center text-slate-500 font-medium py-6">
                      No transactions found
                    </TableCell>
                  </TableRow>
                ) : (
                  transactions.map((txn) => (
                    <TableRow key={txn.id}>
                      <TableCell className="font-medium font-mono text-xs">{txn.txn_id}</TableCell>
                      <TableCell>
                        <Badge className={txn.txn_type === 'CREDIT' ? 'bg-green-100 text-emerald-600 hover:bg-green-100' : 'bg-red-100 text-rose-600 hover:bg-red-100'}>
                          {txn.txn_type}
                        </Badge>
                      </TableCell>
                      <TableCell className="font-semibold">{formatCurrency(txn.amount)}</TableCell>
                      <TableCell>{formatCurrency(txn.balance_before)}</TableCell>
                      <TableCell>{formatCurrency(txn.balance_after)}</TableCell>
                      <TableCell>{txn.description}</TableCell>
                      <TableCell className="text-xs text-slate-500">{formatDateTime(txn.created_at)}</TableCell>
                    </TableRow>
                  ))
                )}
              </TableBody>
            </Table>
          </div>
        </CardContent>
      </Card>

      {/* Information Card */}
      <Card className="bg-slate-50 border border-slate-200 shadow-sm">
        <CardContent className="pt-6">
          <h3 className="font-bold text-slate-800 mb-2">Important Information</h3>
          <ul className="text-sm text-slate-600 space-y-1 list-disc list-inside">
            <li>Automatic account verification (penny drop) fetches account holder and bank name in real time</li>
            <li>If automatic verification cannot fetch the name, you can enter the details manually and proceed with payout</li>
            <li>Payout charges will be deducted from your wallet balance as per your commercial scheme</li>
            <li>TPIN is required for transaction security</li>
          </ul>
        </CardContent>
      </Card>
    </div>
  )
}

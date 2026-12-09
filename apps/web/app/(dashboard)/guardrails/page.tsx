'use client'

import Link from 'next/link'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { DataTable, type DataTableColumn, type DataTableQuery } from '@/components/ui/data-table'
import { Time } from '@/components/ui/time'
import { useSession } from 'next-auth/react'
import { useConfirm } from '@/components/ui/confirm-dialog'
import { useSearchParams, useRouter } from 'next/navigation'
import { toast } from 'sonner'
import {
  Activity,
  BellRing,
  CheckCircle2,
  CheckSquare,
  Edit2,
  Play,
  Plus,
  Search,
  ShieldCheck,
  Sparkles,
  TestTube2,
  Trash2,
  TriangleAlert,
  Wand2,
  X,
  Square,
} from 'lucide-react'
import {
  acknowledgeGuardrailAlert,
  activateContentFilters,
  createGuardrailRule,
  createGuardrailTestCase,
  createPartnerGuardrail,
  deleteGuardrailRule,
  deleteGuardrailTestCase,
  deletePartnerGuardrail,
  evaluateGuardrailAlerts,
  getGuardrailStats,
  healthCheckPartner,
  listContentFilters,
  listGuardrailAlerts,
  listGuardrailEvents,
  listGuardrailRules,
  getGuardrailRulesPage,
  listGuardrailTemplates,
  listGuardrailTestCases,
  listPartnerGuardrails,
  runGuardrailRegression,
  submitGuardrailFeedback,
  testAllGuardrails,
  testGuardrailRule,
  updateGuardrailRule,
  updatePartnerGuardrail,
  apiErrorMessage,
} from '@/lib/api'
import { num } from '@/lib/utils'
import type {
  ContentFilterStatus,
  GuardrailAlertResponse,
  GuardrailEventList,
  GuardrailRegressionReport,
  GuardrailRuleResponse,
  GuardrailStats,
  GuardrailTemplate,
  GuardrailTestCaseResponse,
  GuardrailTestResponse,
  PartnerGuardrailResponse,
} from '@/types/api'
import { ModalFrame } from '@/components/ui/modal-frame'
import { useFormErrors } from '@/lib/form-errors'
import { FieldError } from '@/components/ui/field-error'
import { EntityEmptyState } from '@/components/ui/empty-state'

const inputCls =
  'w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 px-2.5 py-1.5 text-xs placeholder:text-slate-400 dark:placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-rose-500'

const severityColors: Record<string, string> = {
  off: 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300',
  low: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300',
  medium: 'bg-blue-100 text-blue-800 dark:bg-blue-900/40 dark:text-blue-300',
  high: 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300',
  strict: 'bg-rose-100 text-rose-800 dark:bg-rose-900/40 dark:text-rose-300',
  critical: 'bg-rose-100 text-rose-800 dark:bg-rose-900/40 dark:text-rose-300',
}

const decisionColors: Record<string, string> = {
  allow: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300',
  block: 'bg-rose-100 text-rose-800 dark:bg-rose-900/40 dark:text-rose-300',
  modify: 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300',
}

type Tab = 'overview' | 'rules' | 'filters' | 'test-lab' | 'partners' | 'alerts'
const TABS: Tab[] = ['overview', 'rules', 'filters', 'test-lab', 'partners', 'alerts']

type FilterDraft = ContentFilterStatus

type PartnerFormState = {
  id?: string
  provider: string
  name: string
  mode: string
  endpoint_url: string
  timeout_ms: number
  fallback_action: string
  priority: number
  status: string
  config_text: string
  credentials_text: string
  credential_keys?: string[]
}

function emptyPartnerForm(): PartnerFormState {
  return { provider: 'presidio', name: '', mode: 'pre_call', endpoint_url: '', timeout_ms: 2000, fallback_action: 'allow', priority: 200, status: 'active', config_text: '{}', credentials_text: '{}' }
}

export default function GuardrailsPage() {
  const { data: session } = useSession()
  const { confirm, dialog: confirmDialog } = useConfirm()
  const partnerErrors = useFormErrors({ name: 'gr-partner-name', endpoint_url: 'gr-partner-endpoint', config: 'gr-partner-config', credentials: 'gr-partner-credentials' })
  const testForm = useFormErrors({ guardrail_rule_id: 'gr-test-rule', name: 'gr-test-name', input_text: 'gr-test-input' })
  const ruleForm = useFormErrors({ name: 'gr-rule-name', logic: 'gr-rule-logic', config: 'gr-rule-config' })
  const apiKey = (session as any)?.apiKey
  const searchParams = useSearchParams()
  const router = useRouter()

  const activeTab = (TABS.includes(searchParams.get('tab') as Tab) ? searchParams.get('tab') as Tab : 'overview') as Tab
  function setTab(t: Tab) { const p = new URLSearchParams(searchParams.toString()); if (t === 'overview') p.delete('tab'); else p.set('tab', t); router.replace(`?${p.toString()}`, { scroll: false }) }

  const [rules, setRules] = useState<GuardrailRuleResponse[]>([])
  const [stats, setStats] = useState<GuardrailStats | null>(null)
  const [events, setEvents] = useState<GuardrailEventList | null>(null)
  const [templates, setTemplates] = useState<GuardrailTemplate[]>([])
  const [partners, setPartners] = useState<PartnerGuardrailResponse[]>([])
  const [filters, setFilters] = useState<FilterDraft[]>([])
  const [testCases, setTestCases] = useState<GuardrailTestCaseResponse[]>([])
  const [alerts, setAlerts] = useState<GuardrailAlertResponse[]>([])
  const [loading, setLoading] = useState(true)
  // Sections whose data failed to load; shown in a banner instead of silently empty (G-23).
  const [failedSections, setFailedSections] = useState<string[]>([])
  const [refreshingAlerts, setRefreshingAlerts] = useState(false)
  const [savingFilters, setSavingFilters] = useState(false)

  // Rules tab: the table pages, sorts and searches on the server (W3.5 #30); the status filter
  // is in the URL (?rstatus=) and the table reloads whenever loadData() refreshes `rules`.
  const RULE_STATUSES = ['all', 'active', 'disabled', 'draft'] as const
  const statusFilter = (RULE_STATUSES as readonly string[]).includes(searchParams.get('rstatus') ?? '') ? (searchParams.get('rstatus') as string) : 'all'
  function setStatusFilter(next: string) { const p = new URLSearchParams(searchParams.toString()); if (next === 'all') p.delete('rstatus'); else p.set('rstatus', next); p.delete('rule_page'); router.replace(`?${p.toString()}`, { scroll: false }) }
  const [rulesVersion, setRulesVersion] = useState(0)
  const [pageRuleIds, setPageRuleIds] = useState<string[]>([])
  const [selectedRuleIds, setSelectedRuleIds] = useState<string[]>([])
  const [bulkUpdatingRules, setBulkUpdatingRules] = useState(false)

  const [showRuleModal, setShowRuleModal] = useState(false)
  const [editingRule, setEditingRule] = useState<GuardrailRuleResponse | null>(null)
  const [ruleName, setRuleName] = useState('')
  const [ruleDescription, setRuleDescription] = useState('')
  const [ruleMode, setRuleMode] = useState('pre_call')
  const [ruleType, setRuleType] = useState('custom')
  const [ruleSeverity, setRuleSeverity] = useState('medium')
  const [ruleLogic, setRuleLogic] = useState('')
  const [ruleConfigText, setRuleConfigText] = useState('{}')
  const [ruleSkipSystemMessages, setRuleSkipSystemMessages] = useState(false)
  const [savingRule, setSavingRule] = useState(false)

  const [showPartnerModal, setShowPartnerModal] = useState(false)
  const [partnerForm, setPartnerForm] = useState<PartnerFormState>(emptyPartnerForm())
  const [savingPartner, setSavingPartner] = useState(false)

  const [playgroundRuleId, setPlaygroundRuleId] = useState<'all' | string>('all')
  const [playgroundText, setPlaygroundText] = useState('')
  const [playgroundModel, setPlaygroundModel] = useState('gpt-4.1-mini')
  const [playgroundResponse, setPlaygroundResponse] = useState<GuardrailTestResponse | null>(null)
  const [runningPlayground, setRunningPlayground] = useState(false)

  const [testCaseRuleId, setTestCaseRuleId] = useState('')
  const [testCaseName, setTestCaseName] = useState('')
  const [testCaseInput, setTestCaseInput] = useState('')
  const [testCaseExpectedDecision, setTestCaseExpectedDecision] = useState('block')
  const [savingTestCase, setSavingTestCase] = useState(false)

  const [selectedRegressionRuleId, setSelectedRegressionRuleId] = useState('')
  const [runningRegression, setRunningRegression] = useState(false)
  const [regressionReport, setRegressionReport] = useState<GuardrailRegressionReport | null>(null)

  const activeRules = useMemo(() => rules.filter((r) => r.status === 'active'), [rules])
  const testCaseCounts = useMemo(() => { const m = new Map<string, number>(); for (const tc of testCases) m.set(tc.guardrail_rule_id, (m.get(tc.guardrail_rule_id) || 0) + 1); return m }, [testCases])

  useEffect(() => { setRulesVersion((v) => v + 1) }, [rules])
  const fetchRulesPage = useCallback(
    async (q: DataTableQuery) => {
      if (!apiKey) return { items: [], total: 0 }
      const page = await getGuardrailRulesPage(apiKey, { status: statusFilter === 'all' ? undefined : statusFilter }, q)
      setPageRuleIds(page.items.map((r) => r.id))
      return page
    },
    [apiKey, statusFilter],
  )

  async function loadData() {
    if (!apiKey) {
      setLoading(false)
      return
    }
    setLoading(true)
    // Each section loads on its own, so one failing request (even the rule list)
    // doesn't blank the page; failures are named in a banner with a retry (G-23).
    const failed: string[] = []
    const section = <T,>(name: string, request: Promise<T>): Promise<T | null> =>
      request.catch(() => {
        failed.push(name)
        return null
      })
    try {
      const [rulesRes, statsRes, eventsRes, templatesRes, partnersRes, filtersRes, testCasesRes, alertsRes] = await Promise.all([
        section('rules', listGuardrailRules(apiKey, { limit: 200 })),
        section('stats', getGuardrailStats(apiKey, 24)),
        section('recent events', listGuardrailEvents(apiKey, { limit: 12 })),
        section('templates', listGuardrailTemplates(apiKey)),
        section('partner guardrails', listPartnerGuardrails(apiKey)),
        section('content filters', listContentFilters(apiKey)),
        section('test cases', listGuardrailTestCases(apiKey)),
        section('alerts', listGuardrailAlerts(apiKey, { limit: 12 })),
      ])
      setFailedSections(failed)
      if (rulesRes) setRules(rulesRes.items)
      setStats(statsRes)
      setEvents(eventsRes)
      setTemplates(templatesRes ?? [])
      setPartners(partnersRes?.items || [])
      setFilters(filtersRes?.filters || [])
      setTestCases(testCasesRes?.items || [])
      setAlerts(alertsRes?.items || [])
      if (rulesRes) {
        if (!testCaseRuleId && rulesRes.items.length > 0) setTestCaseRuleId(rulesRes.items[0].id)
        if (!selectedRegressionRuleId && rulesRes.items.length > 0) setSelectedRegressionRuleId(rulesRes.items[0].id)
        setSelectedRuleIds((c) => c.filter((id) => rulesRes.items.some((r) => r.id === id)))
      }
    } catch { toast.error('Failed to load guardrails') } finally { setLoading(false) }
  }

  useEffect(() => {
    loadData()
    if (apiKey) {
    }
  }, [apiKey])

  function resetRuleForm() { setRuleName(''); setRuleDescription(''); setRuleMode('pre_call'); setRuleType('custom'); setRuleSeverity('medium'); setRuleLogic(''); setRuleConfigText('{}'); setRuleSkipSystemMessages(false); setEditingRule(null) }
  function openRuleEdit(rule: GuardrailRuleResponse) { setEditingRule(rule); setRuleName(rule.name); setRuleDescription(rule.description || ''); setRuleMode(rule.mode || 'pre_call'); setRuleType(rule.rule_type || 'custom'); setRuleSeverity(rule.severity || 'medium'); setRuleLogic(rule.logic || ''); setRuleConfigText(JSON.stringify(rule.config || {}, null, 2)); setRuleSkipSystemMessages(rule.skip_system_messages || false); setShowRuleModal(true) }
  function applyTemplate(template: GuardrailTemplate) { resetRuleForm(); setRuleName(template.name); setRuleDescription(template.description || ''); setRuleMode(template.mode || 'pre_call'); setRuleType('template'); setRuleSeverity('medium'); setRuleLogic(template.default_logic || ''); setRuleConfigText(JSON.stringify(template.default_config || {}, null, 2)); setShowRuleModal(true) }

  function openPartnerEdit(partner: PartnerGuardrailResponse) { setPartnerForm({ id: partner.id, provider: partner.provider, name: partner.name, mode: partner.mode, endpoint_url: partner.endpoint_url || '', timeout_ms: partner.timeout_ms, fallback_action: partner.fallback_action, priority: partner.priority, status: partner.status, config_text: JSON.stringify(partner.config || {}, null, 2), credentials_text: '{}', credential_keys: partner.credential_keys ?? [] }); setShowPartnerModal(true) }

  async function handleSaveRule(e: React.FormEvent) {
    e.preventDefault()
    if (!apiKey) return
    if (!ruleForm.check({ name: !ruleName.trim() && 'Enter a rule name', config: (() => { try { if (ruleConfigText.trim()) JSON.parse(ruleConfigText); return '' } catch { return 'Must be valid JSON' } })() })) return
    setSavingRule(true)
    try {
      const parsedConfig = ruleConfigText.trim() ? JSON.parse(ruleConfigText) : {}
      if (editingRule) {
        await updateGuardrailRule(apiKey, editingRule.id, { name: ruleName.trim(), description: ruleDescription.trim() || undefined, mode: ruleMode, severity: ruleSeverity, logic: ruleLogic.trim() || undefined, config: parsedConfig, skip_system_messages: ruleSkipSystemMessages })
        toast.success('Guardrail rule updated')
      } else {
        await createGuardrailRule(apiKey, { name: ruleName.trim(), description: ruleDescription.trim() || undefined, mode: ruleMode, rule_type: ruleType, severity: ruleSeverity, logic: ruleLogic.trim() || undefined, config: parsedConfig, status: 'active', skip_system_messages: ruleSkipSystemMessages })
        toast.success('Guardrail rule created')
      }
      setShowRuleModal(false); resetRuleForm(); await loadData()
    } catch (err) { ruleForm.fail(err, 'Failed to save guardrail rule') } finally { setSavingRule(false) }
  }

  async function handleDeleteRule(rule: GuardrailRuleResponse) { if (!apiKey || !(await confirm({ title: `Delete "${rule.name}"?`, destructive: true, confirmLabel: 'Delete' }))) return; try { await deleteGuardrailRule(apiKey, rule.id); toast.success('Deleted'); await loadData() } catch { toast.error('Failed to delete') } }
  async function handleToggleRuleStatus(rule: GuardrailRuleResponse) { if (!apiKey) return; try { await updateGuardrailRule(apiKey, rule.id, { status: rule.status === 'active' ? 'disabled' : 'active' }); toast.success(rule.status === 'active' ? 'Paused' : 'Activated'); await loadData() } catch { toast.error('Failed to update') } }

  async function handleBulkRuleStatus(nextStatus: 'active' | 'disabled') {
    if (!apiKey || selectedRuleIds.length === 0) return
    setBulkUpdatingRules(true)
    try { await Promise.all(selectedRuleIds.map((id) => updateGuardrailRule(apiKey, id, { status: nextStatus }))); toast.success(`${nextStatus === 'active' ? 'Activated' : 'Paused'} ${selectedRuleIds.length} rule(s)`); setSelectedRuleIds([]); await loadData() } catch { toast.error('Failed to update') } finally { setBulkUpdatingRules(false) }
  }

  function toggleRuleSelection(id: string) { setSelectedRuleIds((c) => c.includes(id) ? c.filter((x) => x !== id) : [...c, id]) }
  function toggleAllVisibleRules() { const vis = pageRuleIds; const allSel = vis.length > 0 && vis.every((id) => selectedRuleIds.includes(id)); if (allSel) { setSelectedRuleIds((c) => c.filter((id) => !vis.includes(id))); return }; setSelectedRuleIds((c) => Array.from(new Set([...c, ...vis]))) }

  async function handleSaveFilters() { if (!apiKey) return; setSavingFilters(true); try { await activateContentFilters(apiKey, { filters: filters.map((f) => ({ filter_name: f.filter_name, severity: f.severity, enabled: f.enabled })) }); toast.success('Filters updated'); await loadData() } catch { toast.error('Failed to save') } finally { setSavingFilters(false) } }

  async function handleRunPlayground() {
    if (!apiKey || !playgroundText.trim()) return
    setRunningPlayground(true); setPlaygroundResponse(null)
    try { const payload = { texts: [playgroundText.trim()], model: playgroundModel.trim() || undefined }; const result = playgroundRuleId === 'all' ? await testAllGuardrails(apiKey, payload) : await testGuardrailRule(apiKey, playgroundRuleId, payload); setPlaygroundResponse(result); toast.success('Test complete') } catch { toast.error('Failed') } finally { setRunningPlayground(false) }
  }

  async function handleCreateTestCase(e: React.FormEvent) {
    e.preventDefault()
    if (!apiKey) return
    if (!testForm.check({
      guardrail_rule_id: !testCaseRuleId && 'Choose a rule',
      name: !testCaseName.trim() && 'Enter a test case name',
      input_text: !testCaseInput.trim() && 'Enter the input text to test',
    })) return
    setSavingTestCase(true)
    try { await createGuardrailTestCase(apiKey, { guardrail_rule_id: testCaseRuleId, name: testCaseName.trim(), input_text: testCaseInput.trim(), expected_decision: testCaseExpectedDecision }); toast.success('Test case created'); setTestCaseName(''); setTestCaseInput(''); await loadData() } catch (err) { testForm.fail(err, 'Failed to create test case') } finally { setSavingTestCase(false) }
  }

  async function handleDeleteTestCase(tc: GuardrailTestCaseResponse) { if (!apiKey || !(await confirm({ title: `Delete "${tc.name}"?`, destructive: true, confirmLabel: 'Delete' }))) return; try { await deleteGuardrailTestCase(apiKey, tc.id); toast.success('Deleted'); await loadData() } catch { toast.error('Failed') } }

  async function handleRunRegression(ruleId?: string) {
    const tid = ruleId || selectedRegressionRuleId; if (!apiKey || !tid) return
    setRunningRegression(true); setRegressionReport(null)
    try { const report = await runGuardrailRegression(apiKey, tid); setRegressionReport(report); toast.success(`${report.passed}/${report.total_cases} passed`) } catch { toast.error('Failed') } finally { setRunningRegression(false) }
  }

  async function handleSavePartner(e: React.FormEvent) {
    e.preventDefault()
    if (!apiKey) return
    if (!partnerErrors.check({
      name: !partnerForm.name.trim() && 'Enter a name',
      config: (() => { try { if (partnerForm.config_text.trim()) JSON.parse(partnerForm.config_text); return '' } catch { return 'Must be valid JSON' } })(),
      credentials: (() => { try { if (partnerForm.credentials_text.trim()) JSON.parse(partnerForm.credentials_text); return '' } catch { return 'Must be valid JSON' } })(),
    })) return
    setSavingPartner(true)
    try {
      const config = partnerForm.config_text.trim() ? JSON.parse(partnerForm.config_text) : {}
      const credentials = partnerForm.credentials_text.trim() ? JSON.parse(partnerForm.credentials_text) : {}
      // On edit, credentials merge server-side: fields left out keep their stored secret (G-06).
      const typedCredentials = Object.keys(credentials).length > 0 ? { credentials } : {}
      const payload = { provider: partnerForm.provider, name: partnerForm.name.trim(), mode: partnerForm.mode, endpoint_url: partnerForm.endpoint_url.trim() || undefined, timeout_ms: partnerForm.timeout_ms, fallback_action: partnerForm.fallback_action, priority: partnerForm.priority, status: partnerForm.status, config, ...(partnerForm.id ? typedCredentials : { credentials }) }
      if (partnerForm.id) { await updatePartnerGuardrail(apiKey, partnerForm.id, payload); toast.success('Updated') } else { await createPartnerGuardrail(apiKey, payload); toast.success('Created') }
      setShowPartnerModal(false); setPartnerForm(emptyPartnerForm()); await loadData()
    } catch (err) { partnerErrors.fail(err, 'Failed to save partner guardrail') } finally { setSavingPartner(false) }
  }

  async function handleDeletePartner(p: PartnerGuardrailResponse) { if (!apiKey || !(await confirm({ title: `Delete "${p.name}"?`, description: 'Its stored credentials are deleted too.', destructive: true, confirmLabel: 'Delete' }))) return; try { await deletePartnerGuardrail(apiKey, p.id); toast.success('Deleted'); await loadData() } catch { toast.error('Failed') } }
  async function handleHealthCheckPartner(p: PartnerGuardrailResponse) { if (!apiKey) return; try { const r = await healthCheckPartner(apiKey, p.id); const msg = `${p.name}: ${r.health_status}${r.health_detail ? ` (${r.health_detail})` : ''}`; if (r.health_status === 'unhealthy') toast.error(msg); else toast.success(msg); await loadData() } catch { toast.error('Failed') } }
  async function handleTogglePartnerStatus(p: PartnerGuardrailResponse) { if (!apiKey) return; try { await updatePartnerGuardrail(apiKey, p.id, { status: p.status === 'active' ? 'disabled' : 'active' }); toast.success(p.status === 'active' ? 'Paused' : 'Activated'); await loadData() } catch { toast.error('Failed') } }

  async function handleMarkFalsePositive(eventId: string) { if (!apiKey) return; const reason = prompt('Why false positive? (optional)') || ''; try { await submitGuardrailFeedback(apiKey, eventId, { is_false_positive: true, reason: reason.trim() || undefined }); toast.success('Marked false positive'); await loadData() } catch { toast.error('Failed') } }
  async function handleEvaluateAlerts() { if (!apiKey) return; setRefreshingAlerts(true); try { const created = await evaluateGuardrailAlerts(apiKey, 1, 24); await loadData(); toast.success(created.length > 0 ? `${created.length} alert(s) generated` : 'No new alerts') } catch { toast.error('Failed') } finally { setRefreshingAlerts(false) } }
  async function handleAcknowledgeAlert(id: string) { if (!apiKey) return; try { await acknowledgeGuardrailAlert(apiKey, id); toast.success('Acknowledged'); await loadData() } catch { toast.error('Failed') } }

  if (!apiKey) return <div className="p-8 text-xs text-slate-500">Sign in to view guardrails.</div>

  const allRulesOnPage = pageRuleIds.length > 0 && pageRuleIds.every((id) => selectedRuleIds.includes(id))
  const ruleColumns: DataTableColumn<GuardrailRuleResponse>[] = [
    {
      key: 'select',
      header: 'Select',
      value: () => '',
      render: (rule) => (
        <button type="button" role="checkbox" aria-checked={selectedRuleIds.includes(rule.id)} aria-label={`Select guardrail ${rule.name}`} onClick={() => toggleRuleSelection(rule.id)} className="text-slate-400 hover:text-slate-700 dark:hover:text-slate-200">
          {selectedRuleIds.includes(rule.id) ? <CheckSquare className="h-3.5 w-3.5" /> : <Square className="h-3.5 w-3.5" />}
        </button>
      ),
    },
    {
      key: 'name',
      header: 'Rule',
      sortable: true,
      value: (rule) => rule.name,
      render: (rule) => (
        <div className="min-w-[12rem]">
          <div className="text-xs font-semibold text-slate-900 dark:text-white">{rule.name}</div>
          <div className="mt-0.5 line-clamp-2 text-[10px] text-slate-500">{rule.description || 'No description'}</div>
        </div>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      sortable: true,
      render: (rule) => {
        const isEnforced = rule.status === 'active'
        return (
          <button type="button" role="switch" aria-checked={isEnforced} aria-label={`${isEnforced ? 'Pause' : 'Activate'} guardrail ${rule.name}`} onClick={() => handleToggleRuleStatus(rule)} className="inline-flex items-center gap-1.5">
            <span className={`relative inline-flex h-5 w-9 shrink-0 rounded-full border-2 border-transparent transition-colors ${isEnforced ? 'bg-emerald-600' : 'bg-slate-300 dark:bg-slate-700'}`}>
              <span className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow transition ${isEnforced ? 'translate-x-4' : 'translate-x-0'}`} />
            </span>
            <span className="text-[10px] capitalize text-slate-600 dark:text-slate-300">{rule.status}</span>
          </button>
        )
      },
    },
    { key: 'mode', header: 'Mode', sortable: true, render: (rule) => <span className="rounded-full bg-slate-100 px-1.5 py-0.5 text-[9px] font-semibold uppercase text-slate-600 dark:bg-slate-800 dark:text-slate-300">{rule.mode}</span> },
    { key: 'severity', header: 'Severity', sortable: true, render: (rule) => <span className={`rounded-full px-1.5 py-0.5 text-[9px] font-semibold uppercase ${severityColors[rule.severity] || severityColors.low}`}>{rule.severity}</span> },
    { key: 'rule_type', header: 'Type', sortable: true, render: (rule) => <span className="rounded-full bg-blue-100 px-1.5 py-0.5 text-[9px] font-semibold uppercase text-blue-700 dark:bg-blue-900/30 dark:text-blue-300">{rule.rule_type}</span> },
    { key: 'priority', header: 'Priority', sortable: true, value: (rule) => rule.priority },
    { key: 'tests', header: 'Tests', value: (rule) => testCaseCounts.get(rule.id) || 0, render: (rule) => <span className="text-[10px] text-slate-500">{testCaseCounts.get(rule.id) || 0}{rule.skip_system_messages ? ' · skip sys' : ''}</span> },
    { key: 'created_at', header: 'Created', sortable: true, defaultHidden: true, value: (rule) => rule.created_at, render: (rule) => <Time iso={rule.created_at} className="text-[10px] text-slate-500" /> },
    {
      key: 'actions',
      header: 'Actions',
      value: () => '',
      render: (rule) => (
        <div className="flex gap-1">
          <button onClick={() => openRuleEdit(rule)} aria-label={`Edit guardrail ${rule.name}`} className="flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-0.5 text-[10px] font-medium text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800">
            <Edit2 aria-hidden="true" className="h-2.5 w-2.5" /> Edit
          </button>
          <button onClick={() => { setSelectedRegressionRuleId(rule.id); void handleRunRegression(rule.id) }} aria-label={`Run regression tests for ${rule.name}`} className="flex items-center gap-1 rounded-lg border border-blue-200 px-2 py-0.5 text-[10px] font-medium text-blue-700 hover:bg-blue-50 dark:border-blue-800 dark:text-blue-300 dark:hover:bg-blue-900/20">
            <Play aria-hidden="true" className="h-2.5 w-2.5" /> Regress
          </button>
          <button onClick={() => handleDeleteRule(rule)} aria-label={`Delete guardrail ${rule.name}`} className="flex items-center gap-1 rounded-lg border border-rose-200 px-2 py-0.5 text-[10px] font-medium text-rose-700 hover:bg-rose-50 dark:border-rose-800 dark:text-rose-300 dark:hover:bg-rose-900/20">
            <Trash2 aria-hidden="true" className="h-2.5 w-2.5" /> Del
          </button>
        </div>
      ),
    },
  ]

  return (
    <div className="space-y-3">
      {confirmDialog}
      {failedSections.length > 0 && (
        <div role="alert" className="flex items-center justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:border-rose-900/50 dark:bg-rose-950/30 dark:text-rose-300">
          <span>Couldn&apos;t load: {failedSections.join(', ')}. What&apos;s shown for those sections may be incomplete.</span>
          <button onClick={() => void loadData()} className="shrink-0 rounded-md border border-rose-300 px-2 py-0.5 font-medium hover:bg-rose-100 dark:border-rose-800 dark:hover:bg-rose-900/40">
            Retry
          </button>
        </div>
      )}
      {/* ── Header ───────────────────────────────── */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-rose-500 to-red-600 shadow-lg shadow-rose-500/25">
            <ShieldCheck className="h-5 w-5 text-white" />
          </div>
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-white">Guardrails & Safety</h1>
            <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">Content filters, custom rules, partner checks, test coverage, and enforcement telemetry.</p>
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          <button onClick={() => { resetRuleForm(); setShowRuleModal(true) }} className="flex items-center gap-1 rounded-lg bg-rose-600 px-2.5 py-1 text-[10px] font-semibold text-white hover:bg-rose-700">
            <Plus className="h-3 w-3" /> Add Rule
          </button>
          <button onClick={() => { setPartnerForm(emptyPartnerForm()); setShowPartnerModal(true) }} className="flex items-center gap-1 rounded-lg bg-slate-100 dark:bg-slate-800 px-2.5 py-1 text-[10px] font-semibold text-slate-600 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-700">
            <ShieldCheck className="h-3 w-3" /> Add Partner
          </button>
        </div>
      </div>

      {/* ── KPI strip ────────────────────────────── */}
      <div className="grid grid-cols-8 gap-2">
        {[
          { label: 'Rules', value: rules.length },
          { label: 'Active', value: activeRules.length, accent: true },
          { label: 'Evaluations', value: stats?.total_evaluations ?? '—' },
          { label: 'Block Rate', value: stats?.block_rate != null ? `${(num(stats.block_rate) * 100).toFixed(1)}%` : '—' },
          { label: 'Avg Latency', value: stats?.avg_latency_ms != null ? `${num(stats.avg_latency_ms).toFixed(0)}ms` : '—' },
          { label: 'Partners', value: partners.length },
          { label: 'Templates', value: templates.length },
          { label: 'Alerts', value: alerts.length },
        ].map(({ label, value, accent }) => (
          <div key={label} className="rounded-lg border border-slate-200/80 dark:border-slate-700/60 bg-white/60 dark:bg-slate-900/40 px-2 py-1.5 text-center">
            <p className="text-[10px] text-slate-500 dark:text-slate-400 truncate">{label}</p>
            <p className={`text-sm font-bold ${accent ? 'text-rose-600 dark:text-rose-400' : 'text-slate-900 dark:text-white'}`}>{value}</p>
          </div>
        ))}
      </div>

      {/* ── Tab bar ───────────────────────────────── */}
      <div className="-mx-1 flex items-center gap-1 overflow-x-auto border-b border-slate-200 px-1 pb-px dark:border-slate-700">
        {([
          ['overview', 'Overview'],
          ['rules', 'Rules'],
          ['filters', 'Filters'],
          ['test-lab', 'Test Lab'],
          ['partners', 'Partners'],
          ['alerts', 'Alerts'],
        ] as [Tab, string][]).map(([key, label]) => (
          <button key={key} onClick={() => setTab(key)}
            className={`shrink-0 whitespace-nowrap px-3 py-1.5 text-xs font-semibold rounded-t-lg transition-colors ${activeTab === key ? 'bg-rose-100 dark:bg-rose-900/40 text-rose-700 dark:text-rose-300 border-b-2 border-rose-500' : 'text-slate-500 dark:text-slate-400 hover:text-slate-700 dark:hover:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800'}`}
          >{label}</button>
        ))}
      </div>

      {/* ══════════════════════════════════════════════ */}
      {/* ── OVERVIEW TAB ─────────────────────────────── */}
      {activeTab === 'overview' && (
        <div className="space-y-3">


          {/* Templates */}
          {templates.length > 0 && (
            <div className="rounded-lg border border-slate-200/80 dark:border-slate-700/60 bg-white/60 dark:bg-slate-900/40 p-3 space-y-2">
              <div className="flex items-center gap-2">
                <Sparkles className="h-3.5 w-3.5 text-rose-500" />
                <h3 className="text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase tracking-wider">Templates</h3>
                <span className="text-[10px] text-slate-400">{templates.length} presets</span>
              </div>
              <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-4">
                {templates.map((t) => (
                  <div key={t.template_id} className="rounded-lg border border-slate-200/60 dark:border-slate-700/40 p-2.5 space-y-1.5 hover:shadow-sm transition">
                    <div className="flex items-center gap-1.5">
                      <span className="rounded-full bg-rose-100 dark:bg-rose-900/30 px-1.5 py-0.5 text-[9px] font-semibold text-rose-700 dark:text-rose-300 uppercase">{t.category.replaceAll('_', ' ')}</span>
                      <span className="text-[9px] text-slate-400 uppercase">{t.mode}</span>
                    </div>
                    <h4 className="text-xs font-semibold text-slate-900 dark:text-white">{t.name}</h4>
                    <p className="text-[10px] text-slate-500 line-clamp-2">{t.description}</p>
                    {t.default_logic && (
                      <pre className="rounded bg-slate-950 p-1.5 text-[9px] text-cyan-100 overflow-hidden whitespace-pre-wrap break-words max-h-16">{t.default_logic}</pre>
                    )}
                    <button onClick={() => applyTemplate(t)} className="flex items-center gap-1 rounded-lg bg-rose-100 dark:bg-rose-900/30 px-2 py-1 text-[10px] font-semibold text-rose-700 dark:text-rose-300 hover:bg-rose-200 dark:hover:bg-rose-800/40 w-full justify-center">
                      <Wand2 className="h-3 w-3" /> Use template
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Quick nav */}
          <div className="flex flex-wrap gap-1.5">
            {[
              { label: 'Violations Log', href: '/guardrails/violations' },
              { label: 'Gateway', href: '/gateway' },
              { label: 'Security', href: '/security' },
              { label: 'Tool Registry', href: '/tool-registry' },
              { label: 'Tool Policies', href: '/tool-registry?tab=policies' },
              { label: 'Approvals', href: '/approvals' },
              { label: 'Data Capture', href: '/data-capture' },
              { label: 'Audit Log', href: '/audit' },
              { label: 'Governance', href: '/governance-pack' },
              { label: 'Policy Dry Run', href: '/tool-registry?tab=dry-run' },
              { label: 'Monitoring', href: '/monitoring' },
              { label: 'Budgets', href: '/budgets' },
            ].map(({ label, href }) => (
              <Link key={label} href={href} className="rounded-full bg-rose-100 dark:bg-rose-900/30 px-2.5 py-1 text-[10px] font-semibold text-rose-700 dark:text-rose-300 hover:bg-rose-200 dark:hover:bg-rose-800/40 transition-colors">{label}</Link>
            ))}
          </div>
        </div>
      )}

      {/* ══════════════════════════════════════════════ */}
      {/* ── RULES TAB ────────────────────────────────── */}
      {activeTab === 'rules' && (
        <div className="space-y-3">
          {/* Status filter + bulk (search, sort, paging and CSV are on the table) */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200/80 bg-white/60 px-3 py-1.5 dark:border-slate-700/60 dark:bg-slate-900/40">
            <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
              <div role="group" aria-label="Filter rules by status" className="flex items-center gap-0.5 rounded-lg border border-slate-200 p-0.5 dark:border-slate-700">
                {RULE_STATUSES.map((st) => (
                  <button key={st} type="button" aria-pressed={statusFilter === st} onClick={() => setStatusFilter(st)} className={`rounded-md px-2 py-1 text-[10px] font-semibold capitalize transition-colors ${statusFilter === st ? 'bg-rose-600 text-white' : 'text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800'}`}>
                    {st}
                  </button>
                ))}
              </div>
              <button type="button" onClick={toggleAllVisibleRules} className="flex items-center gap-1 text-[10px] font-semibold text-slate-600 hover:text-slate-900 dark:text-slate-300">
                {allRulesOnPage ? <CheckSquare aria-hidden="true" className="h-3 w-3" /> : <Square aria-hidden="true" className="h-3 w-3" />}
                Select page
              </button>
              <span>{selectedRuleIds.length} selected</span>
              <span>{activeRules.length} enforceable</span>
            </div>
            <div className="flex gap-1">
              <button onClick={() => void handleBulkRuleStatus('active')} disabled={bulkUpdatingRules || selectedRuleIds.length === 0} className="rounded-lg bg-emerald-100 px-2 py-1 text-[10px] font-semibold text-emerald-700 disabled:opacity-40 dark:bg-emerald-900/30 dark:text-emerald-300">Enable</button>
              <button onClick={() => void handleBulkRuleStatus('disabled')} disabled={bulkUpdatingRules || selectedRuleIds.length === 0} className="rounded-lg bg-amber-100 px-2 py-1 text-[10px] font-semibold text-amber-700 disabled:opacity-40 dark:bg-amber-900/30 dark:text-amber-300">Disable</button>
            </div>
          </div>

          {apiKey && (
            <DataTable
              key={`${statusFilter}-${rulesVersion}`}
              label="Guardrail rules"
              urlPrefix="rule_"
              columns={ruleColumns}
              rowKey={(rule) => rule.id}
              fetchPage={fetchRulesPage}
              searchPlaceholder="Search rule name or description…"
              csvFileName="guardrail-rules.csv"
              emptyTitle={statusFilter === 'all' ? undefined : `No ${statusFilter} rules`}
              empty={statusFilter === 'all' ? <EntityEmptyState kind="guardrails" compact canCreate={false} /> : undefined}
            />
          )}
        </div>
      )}

      {/* ══════════════════════════════════════════════ */}
      {/* ── FILTERS TAB ──────────────────────────────── */}
      {activeTab === 'filters' && (
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-xs font-bold text-slate-900 dark:text-white">Built-in Content Filters</h2>
              <p className="text-[10px] text-slate-500">Toggle baseline filters that run alongside custom rules.</p>
            </div>
            <button onClick={handleSaveFilters} disabled={savingFilters} className="rounded-lg bg-rose-600 px-2.5 py-1 text-[10px] font-semibold text-white hover:bg-rose-700 disabled:opacity-50">{savingFilters ? 'Saving…' : 'Save Filters'}</button>
          </div>
          <div className="space-y-2">
            {filters.map((filter, index) => (
              <div key={filter.filter_name} className="rounded-lg border border-slate-200/80 dark:border-slate-700/60 bg-white/60 dark:bg-slate-900/40 p-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <h3 className="text-xs font-semibold text-slate-900 dark:text-white capitalize">{filter.filter_name.replaceAll('_', ' ')}</h3>
                      <span className="rounded-full bg-slate-100 dark:bg-slate-800 px-1.5 py-0.5 text-[9px] font-semibold text-slate-500 uppercase">{filter.category}</span>
                    </div>
                    <p className="text-[10px] text-slate-500 mt-1">{filter.description}</p>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <select aria-label="Severity" value={filter.severity} onChange={(e) => setFilters((c) => c.map((f, i) => i === index ? { ...f, severity: e.target.value } : f))} className={`w-24 ${inputCls}`}>
                      <option value="off">Off</option>
                      <option value="low">Low</option>
                      <option value="medium">Medium</option>
                      <option value="high">High</option>
                      <option value="strict">Strict</option>
                    </select>
                    <button
                      onClick={() => setFilters((c) => c.map((f, i) => i === index ? { ...f, enabled: !f.enabled } : f))}
                      className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors ${filter.enabled ? 'bg-emerald-600' : 'bg-slate-300 dark:bg-slate-700'}`}
                    >
                      <span className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow transition ${filter.enabled ? 'translate-x-4' : 'translate-x-0'}`} />
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* ══════════════════════════════════════════════ */}
      {/* ── TEST LAB TAB ─────────────────────────────── */}
      {activeTab === 'test-lab' && (
        <div className="space-y-3">
          <div className="grid gap-3 xl:grid-cols-2">
            {/* Playground */}
            <div className="rounded-lg border border-slate-200/80 dark:border-slate-700/60 bg-white/60 dark:bg-slate-900/40 p-3 space-y-2">
              <div className="flex items-center gap-2">
                <TestTube2 className="h-3.5 w-3.5 text-blue-500" />
                <h3 className="text-xs font-bold text-slate-900 dark:text-white">Test Playground</h3>
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                <select aria-label="Playground rule ID" value={playgroundRuleId} onChange={(e) => setPlaygroundRuleId(e.target.value)} className={inputCls}>
                  <option value="all">All active guardrails</option>
                  {activeRules.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
                </select>
                <label className="grid min-w-0 gap-1">
                  <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Model hint</span>
                  <input value={playgroundModel} onChange={(e) => setPlaygroundModel(e.target.value)} className={inputCls} placeholder="Model hint" />
                </label>
              </div>
              <label className="grid min-w-0 gap-1">
                <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Paste a prompt or response sample</span>
                <textarea value={playgroundText} onChange={(e) => setPlaygroundText(e.target.value)} placeholder="Paste a prompt or response sample…" className={`${inputCls} min-h-24`} />
              </label>
              <div className="flex flex-wrap gap-1.5">
                <button onClick={handleRunPlayground} disabled={runningPlayground || !playgroundText.trim()} className="flex items-center gap-1 rounded-lg bg-blue-600 px-2.5 py-1 text-[10px] font-semibold text-white hover:bg-blue-700 disabled:opacity-50">
                  <Play className="h-3 w-3" /> {runningPlayground ? 'Running…' : 'Run Test'}
                </button>
                <button onClick={() => { if (!playgroundText.trim()) return; setTestCaseInput(playgroundText); if (playgroundRuleId !== 'all') setTestCaseRuleId(playgroundRuleId); toast.success('Copied to test case form') }} className="flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2.5 py-1 text-[10px] font-semibold text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800">
                  <Plus className="h-3 w-3" /> Save as test case
                </button>
              </div>
              {playgroundResponse && (
                <div className="rounded-lg border border-slate-200/60 dark:border-slate-700/40 p-2 space-y-1.5">
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-semibold text-slate-900 dark:text-white">Decision:</span>
                    <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${decisionColors[playgroundResponse.overall_decision] || decisionColors.allow}`}>{playgroundResponse.overall_decision}</span>
                    <span className="text-[10px] text-slate-400">{num(playgroundResponse.total_latency_ms).toFixed(1)}ms</span>
                  </div>
                  {playgroundResponse.results.map((r) => (
                    <div key={r.guardrail_id} className="rounded border border-slate-100 dark:border-slate-700/30 p-2">
                      <div className="flex items-center justify-between">
                        <span className="text-[10px] font-medium text-slate-900 dark:text-white">{r.guardrail_name}</span>
                        <span className={`rounded-full px-1.5 py-0.5 text-[9px] font-semibold uppercase ${decisionColors[r.decision] || decisionColors.allow}`}>{r.decision}</span>
                      </div>
                      <p className="text-[10px] text-slate-500 mt-0.5">{r.reason || 'No reason'}</p>
                      {r.modified_texts && r.modified_texts.length > 0 && (
                        <pre className="mt-1 rounded bg-amber-50 dark:bg-amber-900/20 p-1.5 text-[9px] text-amber-800 dark:text-amber-200 whitespace-pre-wrap break-words">{r.modified_texts.join('\n\n')}</pre>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Test cases + regression */}
            <div className="rounded-lg border border-slate-200/80 dark:border-slate-700/60 bg-white/60 dark:bg-slate-900/40 p-3 space-y-2">
              <div className="flex items-center gap-2">
                <Activity className="h-3.5 w-3.5 text-emerald-500" />
                <h3 className="text-xs font-bold text-slate-900 dark:text-white">Test Cases & Regression</h3>
              </div>
              <form onSubmit={handleCreateTestCase} noValidate className="space-y-2">
                <div className="grid gap-2 sm:grid-cols-2">
                  <label className="grid min-w-0 gap-1">
                    <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Test case rule ID</span>
                    <select id="gr-test-rule" {...testForm.field('guardrail_rule_id')} value={testCaseRuleId} onChange={(e) => setTestCaseRuleId(e.target.value)} className={inputCls}>
                      <option value="">Select rule</option>
                      {rules.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
                    </select>
                  </label>
                  <FieldError form={testForm} name="guardrail_rule_id" />
                  <label className="grid min-w-0 gap-1">
                    <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Test case expected decision</span>
                    <select value={testCaseExpectedDecision} onChange={(e) => setTestCaseExpectedDecision(e.target.value)} className={inputCls}>
                      <option value="allow">allow</option>
                      <option value="block">block</option>
                      <option value="modify">modify</option>
                    </select>
                  </label>
                </div>
                <div className="grid min-w-0 gap-1">
                  <label htmlFor="gr-test-name" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Test case name</label>
                  <input id="gr-test-name" autoComplete="off" {...testForm.field('name')} value={testCaseName} onChange={(e) => setTestCaseName(e.target.value)} placeholder="Test case name" className={inputCls} />
                  <FieldError form={testForm} name="name" />
                </div>
                <div className="grid min-w-0 gap-1">
                  <label htmlFor="gr-test-input" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Input text</label>
                  <textarea id="gr-test-input" {...testForm.field('input_text')} value={testCaseInput} onChange={(e) => setTestCaseInput(e.target.value)} placeholder="Input text…" className={`${inputCls} min-h-16`} />
                  <FieldError form={testForm} name="input_text" />
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <button type="submit" disabled={savingTestCase || !testCaseRuleId || !testCaseName.trim() || !testCaseInput.trim()} className="rounded-lg bg-slate-900 dark:bg-slate-100 px-2.5 py-1 text-[10px] font-semibold text-white dark:text-slate-900 hover:bg-slate-700 dark:hover:bg-white disabled:opacity-50">{savingTestCase ? 'Saving…' : 'Add test case'}</button>
                  <select aria-label="Selected regression rule ID" value={selectedRegressionRuleId} onChange={(e) => setSelectedRegressionRuleId(e.target.value)} className={`w-auto ${inputCls}`}>
                    <option value="">Run regression for…</option>
                    {rules.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
                  </select>
                  <button type="button" onClick={() => void handleRunRegression()} disabled={runningRegression || !selectedRegressionRuleId} className="flex items-center gap-1 rounded-lg bg-blue-100 dark:bg-blue-900/30 px-2.5 py-1 text-[10px] font-semibold text-blue-700 dark:text-blue-300 disabled:opacity-50">
                    <Play className="h-3 w-3" /> {runningRegression ? 'Running…' : 'Run'}
                  </button>
                </div>
              </form>
              <div className="space-y-1.5 max-h-64 overflow-y-auto">
                {testCases.length === 0 ? (
                  <div className="py-6 text-center text-[10px] text-slate-400">No test cases yet.</div>
                ) : testCases.slice(0, 10).map((tc) => (
                  <div key={tc.id} className="flex items-start justify-between gap-2 rounded border border-slate-100 dark:border-slate-700/30 p-2">
                    <div>
                      <span className="text-[10px] font-medium text-slate-900 dark:text-white">{tc.name}</span>
                      <span className="ml-1 text-[9px] text-slate-400">expects: {tc.expected_decision}</span>
                      <p className="text-[10px] text-slate-500 line-clamp-1 mt-0.5">{tc.input_text}</p>
                    </div>
                    <button aria-label={`Delete test case ${tc.name}`} onClick={() => handleDeleteTestCase(tc)} className="text-slate-400 hover:text-rose-500"><Trash2 aria-hidden="true" className="h-3 w-3" /></button>
                  </div>
                ))}
              </div>
              {regressionReport && (
                <div className="rounded-lg border border-slate-200/60 dark:border-slate-700/40 p-2 space-y-1.5">
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-semibold text-slate-900 dark:text-white">{regressionReport.guardrail_name}</span>
                    <span className="text-[10px] text-slate-400">{regressionReport.passed}/{regressionReport.total_cases} passed</span>
                  </div>
                  {regressionReport.results.map((r) => (
                    <div key={r.test_case_id} className="flex items-center justify-between rounded border border-slate-100 dark:border-slate-700/30 p-1.5">
                      <div>
                        <span className="text-[10px] font-medium text-slate-900 dark:text-white">{r.test_case_name}</span>
                        <span className="ml-1 text-[9px] text-slate-400">expected {r.expected_decision} / actual {r.actual_decision} / {num(r.latency_ms).toFixed(1)}ms</span>
                      </div>
                      <span className={`rounded-full px-1.5 py-0.5 text-[9px] font-semibold ${r.passed ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300' : 'bg-rose-100 text-rose-700 dark:bg-rose-900/30 dark:text-rose-300'}`}>{r.passed ? 'Pass' : 'Fail'}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* ══════════════════════════════════════════════ */}
      {/* ── PARTNERS TAB ─────────────────────────────── */}
      {activeTab === 'partners' && (
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-xs font-bold text-slate-900 dark:text-white">Partner Guardrails</h2>
              <p className="text-[10px] text-slate-500">{partners.length} external vendor(s) configured.</p>
              <p role="note" className="mt-1 text-[10px] text-slate-500">
                The gateway calls OpenAI moderation, Lakera, Presidio and Guardrails AI partners in the guardrail stage, in priority order with your rules; one that times out or errors follows its fallback. Bedrock, Model Armor, Prompt Security and Lasso are stored but not enforced. Health sends a probe the way the gateway would.
              </p>
            </div>
          </div>
          {partners.length === 0 ? (
            <div className="py-12 text-center text-xs text-slate-400">No partner guardrails configured.</div>
          ) : (
            <div className="grid gap-2 lg:grid-cols-2">
              {partners.map((p) => (
                <div key={p.id} className="rounded-lg border border-slate-200/80 dark:border-slate-700/60 bg-white/60 dark:bg-slate-900/40 p-3">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-1.5">
                        <h3 className="text-xs font-semibold text-slate-900 dark:text-white">{p.name}</h3>
                        <span className="rounded-full bg-slate-100 dark:bg-slate-800 px-1.5 py-0.5 text-[9px] font-semibold text-slate-500 uppercase">{p.provider}</span>
                        {p.enforced
                          ? <span data-testid="partner-enforced" className="rounded-full bg-blue-100 px-1.5 py-0.5 text-[9px] font-semibold text-blue-700 dark:bg-blue-900/30 dark:text-blue-300">enforced</span>
                          : <span data-testid="partner-not-enforced" className="rounded-full bg-amber-100 px-1.5 py-0.5 text-[9px] font-semibold text-amber-800 dark:bg-amber-900/30 dark:text-amber-200">not enforced</span>}
                        <span className={`rounded-full px-1.5 py-0.5 text-[9px] font-semibold ${p.health_status === 'healthy' ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300' : p.health_status === 'unhealthy' ? 'bg-rose-100 text-rose-700 dark:bg-rose-900/30 dark:text-rose-300' : 'bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400'}`}>{p.health_status || 'unchecked'}</span>
                      </div>
                      <div className="flex flex-wrap gap-1.5 mt-1.5">
                        {[`${p.mode} mode`, `${p.timeout_ms}ms timeout`, `fallback: ${p.fallback_action}`, `${p.total_calls} calls`, `$${num(p.total_cost_usd || 0).toFixed(2)} cost`].map((chip) => (
                          <span key={chip} className="rounded-full bg-slate-100 dark:bg-slate-800 px-1.5 py-0.5 text-[9px] text-slate-500">{chip}</span>
                        ))}
                      </div>
                    </div>
                    <button aria-label={p.status === 'active' ? `Pause ${p.name}` : `Activate ${p.name}`} onClick={() => handleTogglePartnerStatus(p)} className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors ${p.status === 'active' ? 'bg-emerald-600' : 'bg-slate-300 dark:bg-slate-700'}`}>
                      <span className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow transition ${p.status === 'active' ? 'translate-x-4' : 'translate-x-0'}`} />
                    </button>
                  </div>
                  <div className="mt-2 flex gap-1">
                    <button onClick={() => openPartnerEdit(p)} aria-label={`Edit partner guardrail ${p.name}`} className="flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2 py-0.5 text-[10px] font-medium text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"><Edit2 className="h-2.5 w-2.5" /> Edit</button>
                    <button onClick={() => handleHealthCheckPartner(p)} className="flex items-center gap-1 rounded-lg border border-blue-200 dark:border-blue-800 px-2 py-0.5 text-[10px] font-medium text-blue-700 dark:text-blue-300 hover:bg-blue-50 dark:hover:bg-blue-900/20"><Activity className="h-2.5 w-2.5" /> Health</button>
                    <button onClick={() => handleDeletePartner(p)} className="flex items-center gap-1 rounded-lg border border-rose-200 dark:border-rose-800 px-2 py-0.5 text-[10px] font-medium text-rose-700 dark:text-rose-300 hover:bg-rose-50 dark:hover:bg-rose-900/20"><Trash2 className="h-2.5 w-2.5" /> Del</button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* ══════════════════════════════════════════════ */}
      {/* ── ALERTS TAB ───────────────────────────────── */}
      {activeTab === 'alerts' && (
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-xs font-bold text-slate-900 dark:text-white">Alerts & Live Events</h2>
              <p className="text-[10px] text-slate-500">Production alerts, false-positive tracking, and recent enforcement events.</p>
            </div>
            <div className="flex items-center gap-1.5">
              <button onClick={handleEvaluateAlerts} disabled={refreshingAlerts} className="flex items-center gap-1 rounded-lg bg-amber-500 px-2.5 py-1 text-[10px] font-semibold text-white hover:bg-amber-600 disabled:opacity-50">
                <TriangleAlert className="h-3 w-3" /> {refreshingAlerts ? 'Evaluating…' : 'Evaluate'}
              </button>
              <Link href="/guardrails/violations" className="flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2.5 py-1 text-[10px] font-semibold text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800">
                <Activity className="h-3 w-3" /> Violations Log
              </Link>
            </div>
          </div>

          {/* Alerts */}
          <div className="space-y-1.5">
            {alerts.length === 0 ? (
              <div className="py-8 text-center text-[10px] text-slate-400">No alerts recorded yet.</div>
            ) : alerts.map((alert) => (
              <div key={alert.id} className="rounded-lg border border-slate-200/80 dark:border-slate-700/60 bg-white/60 dark:bg-slate-900/40 p-2.5">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-1.5">
                      <h4 className="text-xs font-semibold text-slate-900 dark:text-white">{alert.title}</h4>
                      <span className={`rounded-full px-1.5 py-0.5 text-[9px] font-semibold uppercase ${severityColors[alert.severity] || severityColors.medium}`}>{alert.severity}</span>
                    </div>
                    <p className="text-[10px] text-slate-500 mt-0.5">{alert.description || 'No description'}</p>
                    <span className="text-[9px] text-slate-400">{alert.alert_type} {alert.guardrail_name ? `— ${alert.guardrail_name}` : ''}</span>
                  </div>
                  {alert.status !== 'acknowledged' && (
                    <button onClick={() => handleAcknowledgeAlert(alert.id)} className="flex items-center gap-1 rounded-lg bg-emerald-100 dark:bg-emerald-900/30 px-2 py-0.5 text-[10px] font-semibold text-emerald-700 dark:text-emerald-300 hover:bg-emerald-200 dark:hover:bg-emerald-800/40">
                      <CheckCircle2 className="h-3 w-3" /> Ack
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>

          {/* Recent events */}
          <div className="rounded-lg border border-slate-200/80 dark:border-slate-700/60 bg-white/60 dark:bg-slate-900/40 overflow-hidden">
            <div className="border-b border-slate-200/60 dark:border-slate-700/40 px-3 py-2">
              <h3 className="text-xs font-bold text-slate-900 dark:text-white">Recent Enforcement Events</h3>
            </div>
            <div className="max-h-80 overflow-y-auto divide-y divide-slate-100/60 dark:divide-slate-700/30">
              {events?.items?.length ? events.items.map((event) => (
                <div key={event.id} className="px-3 py-2">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="text-xs font-medium text-slate-900 dark:text-white truncate max-w-[200px]">{event.guardrail_name}</span>
                        <span className={`shrink-0 rounded-full px-1.5 py-0.5 text-[9px] font-semibold uppercase ${decisionColors[event.decision] || decisionColors.allow}`}>{event.decision}</span>
                        {event.is_false_positive && <span className="shrink-0 rounded-full bg-violet-100 dark:bg-violet-900/30 px-1.5 py-0.5 text-[9px] font-semibold text-violet-700 dark:text-violet-300">FP</span>}
                      </div>
                      <p className="text-[10px] text-slate-500 mt-0.5 line-clamp-1">{event.reason || 'No reason'}</p>
                      <span className="text-[9px] text-slate-400">{event.model || '—'} · {num(event.latency_ms).toFixed(1)}ms · {new Date(event.created_at).toLocaleString()}</span>
                    </div>
                    {!event.is_false_positive && event.decision !== 'allow' && (
                      <button onClick={() => handleMarkFalsePositive(event.id)} className="shrink-0 rounded-lg border border-violet-200 dark:border-violet-800 px-2 py-0.5 text-[10px] font-medium text-violet-700 dark:text-violet-300 hover:bg-violet-50 dark:hover:bg-violet-900/20 whitespace-nowrap">Mark FP</button>
                    )}
                  </div>
                </div>
              )) : (
                <div className="py-8 text-center text-[10px] text-slate-400">No recent events.</div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* ══════════════════════════════════════════════ */}
      {/* ── RULE MODAL ───────────────────────────────── */}
      {showRuleModal && (
        <ModalFrame onClose={() => setShowRuleModal(false)} className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-sm">
          <div className="w-full max-w-xl rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-100 dark:border-slate-800 px-4 py-3">
              <h2 className="text-sm font-bold text-slate-900 dark:text-white">{editingRule ? 'Edit Rule' : 'Create Rule'}</h2>
              <button aria-label="Close" onClick={() => setShowRuleModal(false)} className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"><X aria-hidden="true" className="h-4 w-4" /></button>
            </div>
            <form onSubmit={handleSaveRule} noValidate className="p-4 space-y-3">
              <div className="grid min-w-0 gap-1">
                <label htmlFor="gr-rule-name" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Rule name</label>
                <input id="gr-rule-name" autoComplete="off" {...ruleForm.field('name')} required value={ruleName} onChange={(e) => setRuleName(e.target.value)} className={inputCls} placeholder="Rule name" />
                <FieldError form={ruleForm} name="name" />
              </div>
              <label className="grid min-w-0 gap-1">
                <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Description</span>
                <textarea value={ruleDescription} onChange={(e) => setRuleDescription(e.target.value)} className={`${inputCls} min-h-16`} placeholder="Description" />
              </label>
              <div className="grid gap-2 sm:grid-cols-3">
                <label className="grid min-w-0 gap-1">
                  <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Rule mode</span>
                  <select value={ruleMode} onChange={(e) => setRuleMode(e.target.value)} className={inputCls}>
                    <option value="pre_call">pre_call</option>
                    <option value="post_call">post_call</option>
                    <option value="during_call">during_call</option>
                    <option value="both">both</option>
                  </select>
                </label>
                <label className="grid min-w-0 gap-1">
                  <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Rule type</span>
                  <select value={ruleType} onChange={(e) => setRuleType(e.target.value)} disabled={Boolean(editingRule)} className={inputCls}>
                    <option value="custom">custom</option>
                    <option value="template">template</option>
                  </select>
                </label>
                <label className="grid min-w-0 gap-1">
                  <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Rule severity</span>
                  <select value={ruleSeverity} onChange={(e) => setRuleSeverity(e.target.value)} className={inputCls}>
                    <option value="low">low</option>
                    <option value="medium">medium</option>
                    <option value="high">high</option>
                    <option value="strict">strict</option>
                  </select>
                </label>
              </div>
              <div className="grid min-w-0 gap-1">
                <label htmlFor="gr-rule-logic" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Guardrail logic</label>
                <textarea id="gr-rule-logic" {...ruleForm.field('logic')} value={ruleLogic} onChange={(e) => setRuleLogic(e.target.value)} className={`${inputCls} min-h-28 font-mono`} placeholder="Logic (e.g. result = block('Detected secret'))" />
                <FieldError form={ruleForm} name="logic" />
              </div>
              <p className="text-[10px] text-slate-500 dark:text-slate-400">
                Guardrail language: a safe Python subset (assignments, if/for, comprehensions, f-strings, common str/list/dict methods, re.search/sub/findall). Inputs: texts, tool_calls, model, metadata… Set <code>result</code> to allow(), block(reason) or modify(texts=…). Other constructs are rejected on save.
              </p>
              <div className="grid min-w-0 gap-1">
                <label htmlFor="gr-rule-config" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Rule config</label>
                <textarea id="gr-rule-config" {...ruleForm.field('config')} value={ruleConfigText} onChange={(e) => setRuleConfigText(e.target.value)} className={`${inputCls} min-h-16 font-mono`} placeholder='Config JSON (e.g. {"threshold": 0.8})' />
                <FieldError form={ruleForm} name="config" />
              </div>
              <label className="flex items-center gap-2 text-xs text-slate-600 dark:text-slate-300">
                <input type="checkbox" checked={ruleSkipSystemMessages} onChange={(e) => setRuleSkipSystemMessages(e.target.checked)} />
                Skip system messages
              </label>
              <div className="flex justify-end gap-1.5 border-t border-slate-100 dark:border-slate-800 pt-3">
                <button type="button" onClick={() => setShowRuleModal(false)} className="rounded-lg border border-slate-200 dark:border-slate-700 px-3 py-1.5 text-xs font-medium text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800">Cancel</button>
                <button type="submit" disabled={savingRule || !ruleName.trim()} className="rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50">{savingRule ? 'Saving…' : editingRule ? 'Update' : 'Create'}</button>
              </div>
            </form>
          </div>
        </ModalFrame>
      )}

      {/* ── PARTNER MODAL ────────────────────────────── */}
      {showPartnerModal && (
        <ModalFrame onClose={() => setShowPartnerModal(false)} className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-sm">
          <div className="w-full max-w-xl rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-100 dark:border-slate-800 px-4 py-3">
              <h2 className="text-sm font-bold text-slate-900 dark:text-white">{partnerForm.id ? 'Edit Partner' : 'Add Partner'}</h2>
              <button aria-label="Close" onClick={() => setShowPartnerModal(false)} className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"><X className="h-4 w-4" /></button>
            </div>
            <form onSubmit={handleSavePartner} noValidate className="p-4 space-y-3">
              <div className="grid gap-2 sm:grid-cols-2">
                <label className="grid min-w-0 gap-1">
                  <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Provider</span>
                  <select value={partnerForm.provider} onChange={(e) => setPartnerForm((c) => ({ ...c, provider: e.target.value }))} disabled={Boolean(partnerForm.id)} className={inputCls}>
                    {['openai_moderation', 'lakera', 'presidio', 'guardrails_ai'].map((p) => <option key={p} value={p}>{p}</option>)}
                    <optgroup label="Stored, not enforced">
                      {['bedrock', 'google_model_armor', 'prompt_security', 'lasso'].map((p) => <option key={p} value={p}>{p}</option>)}
                    </optgroup>
                  </select>
                </label>
                <div className="grid min-w-0 gap-1">
                  <label htmlFor="gr-partner-name" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Name</label>
                  <input id="gr-partner-name" autoComplete="off" {...partnerErrors.field('name')} value={partnerForm.name} onChange={(e) => setPartnerForm((c) => ({ ...c, name: e.target.value }))} className={inputCls} placeholder="Name" />
                  <FieldError form={partnerErrors} name="name" />
                </div>
              </div>
              <div className="grid gap-2 sm:grid-cols-3">
                <label className="grid min-w-0 gap-1">
                  <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Mode</span>
                  <select value={partnerForm.mode} onChange={(e) => setPartnerForm((c) => ({ ...c, mode: e.target.value }))} className={inputCls}>
                    <option value="pre_call">pre_call</option>
                    <option value="post_call">post_call</option>
                    <option value="during_call">during_call</option>
                    <option value="both">both</option>
                  </select>
                </label>
                <label className="grid min-w-0 gap-1">
                  <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Timeout (ms)</span>
                  <input type="number" min={100} max={30000} value={partnerForm.timeout_ms} onChange={(e) => setPartnerForm((c) => ({ ...c, timeout_ms: Number(e.target.value) || 2000 }))} className={inputCls} placeholder="Timeout (ms)" />
                </label>
                <label className="grid min-w-0 gap-1">
                  <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Priority</span>
                  <input type="number" min={0} value={partnerForm.priority} onChange={(e) => setPartnerForm((c) => ({ ...c, priority: Number(e.target.value) || 200 }))} className={inputCls} placeholder="Priority" />
                </label>
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                <div className="grid min-w-0 gap-1">
                  <label htmlFor="gr-partner-endpoint" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Endpoint URL</label>
                  <input id="gr-partner-endpoint" autoComplete="url" {...partnerErrors.field('endpoint_url')} value={partnerForm.endpoint_url} onChange={(e) => setPartnerForm((c) => ({ ...c, endpoint_url: e.target.value }))} className={inputCls} placeholder="Endpoint URL" />
                  <FieldError form={partnerErrors} name="endpoint_url" />
                </div>
                <label className="grid min-w-0 gap-1">
                  <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Fallback action</span>
                  <select value={partnerForm.fallback_action} onChange={(e) => setPartnerForm((c) => ({ ...c, fallback_action: e.target.value }))} className={inputCls}>
                    <option value="allow">allow</option>
                    <option value="block">block</option>
                  </select>
                </label>
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                <div className="grid min-w-0 gap-1">
                  <label htmlFor="gr-partner-config" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Config JSON</label>
                  <textarea id="gr-partner-config" {...partnerErrors.field('config')} value={partnerForm.config_text} onChange={(e) => setPartnerForm((c) => ({ ...c, config_text: e.target.value }))} className={`${inputCls} min-h-24 font-mono`} placeholder="Config JSON" />
                  <FieldError form={partnerErrors} name="config" />
                </div>
                <div className="space-y-1">
                  <div className="grid min-w-0 gap-1 w-full">
                    <label htmlFor="gr-partner-credentials" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Credentials JSON</label>
                    <textarea id="gr-partner-credentials" {...partnerErrors.field('credentials')} value={partnerForm.credentials_text} onChange={(e) => setPartnerForm((c) => ({ ...c, credentials_text: e.target.value }))} className={`${inputCls} min-h-24 w-full font-mono`} placeholder="Credentials JSON" />
                    <FieldError form={partnerErrors} name="credentials" />
                  </div>
                  {partnerForm.id && (
                    <p className="text-[10px] text-slate-500">
                      Stored: {partnerForm.credential_keys?.length ? partnerForm.credential_keys.join(', ') : 'none'}. Only the fields you type are replaced; the rest are kept.
                    </p>
                  )}
                </div>
              </div>
              <div className="flex justify-end gap-1.5 border-t border-slate-100 dark:border-slate-800 pt-3">
                <button type="button" onClick={() => setShowPartnerModal(false)} className="rounded-lg border border-slate-200 dark:border-slate-700 px-3 py-1.5 text-xs font-medium text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800">Cancel</button>
                <button type="submit" disabled={savingPartner || !partnerForm.name.trim()} className="rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50">{savingPartner ? 'Saving…' : partnerForm.id ? 'Update' : 'Create'}</button>
              </div>
            </form>
          </div>
        </ModalFrame>
      )}
    </div>
  )
}

import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// --- 跨模块联动 API ---

export async function loadCrossDashboard(): Promise<any> {
  const response = await request('/api/cross/dashboard')
  if (!response.ok) throw new Error('跨模块看板读取失败')
  return await response.json()
}

export async function loadRouteObservations(routeId: number): Promise<any> {
  const response = await request(`/api/cross/route/${routeId}/observations`)
  if (!response.ok) throw new Error('路线关联观测加载失败')
  return await response.json()
}

export async function loadRouteIllegalClues(routeId: number): Promise<any> {
  const response = await request(`/api/cross/route/${routeId}/illegal-clues`)
  if (!response.ok) throw new Error('路线关联线索加载失败')
  return await response.json()
}

export async function loadReportSummary(reportId: number): Promise<any> {
  const response = await request(`/api/cross/report/${reportId}/summary`)
  if (!response.ok) throw new Error('报告汇总加载失败')
  return await response.json()
}

// --- 拨付差错待核联 / 拨付汇总 / 资金分卷 ---

export async function loadFundingReconciliation(params: {
  reportId?: number
  scopeIds?: number[]
} = {}): Promise<any> {
  const query = new URLSearchParams()
  if (params.reportId !== undefined) query.set('report_id', String(params.reportId))
  if (params.scopeIds?.length) query.set('scope_ids', params.scopeIds.join(','))
  const suffix = query.toString() ? `?${query.toString()}` : ''
  const response = await request(`/api/funding/reconciliation${suffix}`)
  if (!response.ok) throw new Error('拨付汇总读取失败')
  return await response.json()
}

export async function runFundingCheck(body: {
  scopeIds?: number[]
  reportId?: number
  note?: string
  actor?: string
}): Promise<any> {
  const response = await request('/api/funding/reconciliation/check', {
    method: 'POST',
    body: JSON.stringify({
      scope_ids: body.scopeIds,
      report_id: body.reportId,
      note: body.note,
      actor: body.actor,
    }),
  })
  return await response.json()
}

export async function loadSlips(options: { status?: string; openOnly?: boolean } = {}): Promise<any> {
  const query = new URLSearchParams()
  if (options.status) query.set('status', options.status)
  if (options.openOnly) query.set('open_only', 'true')
  const suffix = query.toString() ? `?${query.toString()}` : ''
  const response = await request(`/api/funding/slips${suffix}`)
  if (!response.ok) throw new Error('拨付差错待核联读取失败')
  return await response.json()
}

export async function loadSlip(slipId: number): Promise<any> {
  const response = await request(`/api/funding/slips/${slipId}`)
  if (!response.ok) throw new Error('待核详情读取失败')
  return await response.json()
}

export async function submitCorrection(
  slipId: number,
  body: {
    correctionNo?: string
    amount: string | number
    credential?: string
    submitter?: string
    remark?: string
  },
): Promise<any> {
  const response = await request(`/api/funding/slips/${slipId}/corrections`, {
    method: 'POST',
    body: JSON.stringify({
      correction_no: body.correctionNo,
      amount: body.amount,
      credential: body.credential,
      submitter: body.submitter ?? '财务',
      remark: body.remark,
    }),
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(data?.detail || '更正提交失败')
  return data
}

export async function approveCorrection(correctionId: number, approver = '资金复核'): Promise<any> {
  const response = await request(`/api/funding/corrections/${correctionId}/approve`, {
    method: 'POST',
    body: JSON.stringify({ approver }),
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(data?.detail || '更正核准失败')
  return data
}

export async function rejectCorrection(correctionId: number, remark?: string): Promise<any> {
  const response = await request(`/api/funding/corrections/${correctionId}/reject`, {
    method: 'POST',
    body: JSON.stringify({ approver: '资金复核', remark }),
  })
  return await response.json()
}

export async function previewVolume(body: {
  title?: string
  scopeIds?: number[]
}): Promise<any> {
  const response = await request('/api/funding/volumes/preview', {
    method: 'POST',
    body: JSON.stringify({ title: body.title, scope_ids: body.scopeIds }),
  })
  if (!response.ok) throw new Error('分卷预检失败')
  return await response.json()
}

export async function createVolume(body: {
  title?: string
  scopeIds?: number[]
  signer?: string
  remark?: string
}): Promise<any> {
  const response = await request('/api/funding/volumes', {
    method: 'POST',
    body: JSON.stringify({
      title: body.title,
      scope_ids: body.scopeIds,
      signer: body.signer ?? '编制组',
      remark: body.remark,
    }),
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(data?.detail || '分卷签发失败')
  return data
}

export async function loadVolumes(): Promise<any> {
  const response = await request('/api/funding/volumes')
  if (!response.ok) throw new Error('资金分卷读取失败')
  return await response.json()
}

export async function recheckReport(reportId: number, note?: string): Promise<any> {
  const response = await request(`/api/cross/report/${reportId}/recheck`, {
    method: 'POST',
    body: JSON.stringify({ actor: '编制员', note }),
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(data?.detail || '重送核对失败')
  return data
}

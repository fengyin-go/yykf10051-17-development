/** 芯样批量分样接口封装：批次报送、交接回执、实验室接收、延后补采与长度更正。 */
import { request } from './client'

export const USE_TEST = '抗压试验'
export const USE_RETAIN = '长期留样'
export const USE_OPTIONS = [USE_TEST, USE_RETAIN] as const

export type SubsampleState = '待交接' | '已交接' | '已接收' | '已延后'

export type SplitLineInput = {
  芯样编号: string
  用途: string
  需求长度: number | string
  安排长度?: number | string
  实测长度?: number | string
  设计长度?: number | string
}

export type SplitSubmitPayload = {
  批次号?: string
  提交人?: string
  试验室编号?: string
  备注?: string
  items: SplitLineInput[]
}

export type Subsample = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  取样编号: string
  材料类型: string
  子样编号: string
  身份键: string
  分样批次号: string
  上游芯样编号: string
  用途: string
  用途代码?: string
  需求长度: number | null
  安排长度: number | null
  实测可用长度: number | null
  交接长度: number | null
  交接回执号: string | null
  交接时间?: string | null
  交接人?: string | null
  实收长度: number | null
  已收长度?: number | null
  接收编号: string | null
  接收时间?: string | null
  接收人?: string | null
  待复核差额: number
  复核状态: string
  待补采长度: number
  补采依据: string
  子样状态: SubsampleState | string
  部分交接?: boolean
  附注?: string
  [field: string]: unknown
}

export type Reconciliation = {
  芯样编号: string
  实测长度: number | null
  设计长度: number | null
  需求合计: number
  安排合计: number
  已交接合计: number
  已收长度: number
  待复核差额: number
  待补采长度: number
  剩余可交接: number | null
  容量提示: string
  子样数: number
}

export type SplitEvent = { 时间: string; 类型: string; 内容: string }

export type SplitBatch = {
  id: number
  批次号: string
  状态: string
  提交人: string
  试验室编号: string
  备注?: string
  创建时间: string
  最近提交时间: string
  重提次数: number
  事件?: SplitEvent[]
  芯样编号列表: string[]
  明细?: SplitLineInput[]
  子样数?: number
  长度核对?: Reconciliation[]
  subsamples?: Subsample[]
}

export type SplitOverview = {
  ok: boolean
  totals: {
    批次数: number
    子样数: number
    待交接数: number
    已交接数: number
    已接收数: number
    已延后续数: number
    已收长度: number
    交接长度: number
    待复核差额: number
    待补采长度: number
  }
  batches: SplitBatch[]
  subsamples: Subsample[]
  cores: { id: number; 芯样编号: string; 设计长度: number | null; 实测长度: number | null; 采集位置: string }[]
  reconciliations: Reconciliation[]
}

export type SplitActionResult = {
  ok: boolean
  message: string
  entry?: Subsample
  batch?: SplitBatch
  subsamples?: Subsample[]
  reconciliations?: Reconciliation[]
  replayed?: boolean
  created?: number
  kept?: number
  code?: string
  details?: Record<string, unknown>
}

async function postSplit<T>(path: string, body: Record<string, unknown>): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  if (!response.ok) {
    let detail = `接口返回 ${response.status}`
    try {
      const data = await response.json()
      if (data?.message) detail = data.message
    } catch {
      /* 非 JSON 错误体时保留状态码提示 */
    }
    throw new Error(detail)
  }
  return (await response.json()) as T
}

async function getSplit<T>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) throw new Error(`分样数据读取失败（${response.status}）`)
  return (await response.json()) as T
}

export function loadSplitOverview(): Promise<SplitOverview> {
  return getSplit<SplitOverview>('/api/core/split/overview')
}

export function submitSplit(payload: SplitSubmitPayload): Promise<SplitActionResult> {
  return postSplit<SplitActionResult>('/api/core/split/submit', payload as unknown as Record<string, unknown>)
}

export function formHandover(
  subId: number,
  body: { 长度?: number | string; 交接人?: string; 备注?: string; 策略?: string } = {},
): Promise<SplitActionResult> {
  return postSplit<SplitActionResult>(`/api/core/split/subsamples/${subId}/handover`, body)
}

export function confirmReceipt(
  subId: number,
  body: { 实收长度?: number | string; 接收人?: string; 接收编号?: string; 备注?: string } = {},
): Promise<SplitActionResult> {
  return postSplit<SplitActionResult>(`/api/core/split/subsamples/${subId}/receive`, body)
}

export function deferSubsample(
  subId: number,
  body: { 补采长度?: number | string; 原因?: string } = {},
): Promise<SplitActionResult> {
  return postSplit<SplitActionResult>(`/api/core/split/subsamples/${subId}/defer`, body)
}

export function correctCoreMeasure(body: {
  芯样编号: string
  实测长度: number | string
  设计长度?: number | string
  备注?: string
}): Promise<SplitActionResult> {
  return postSplit<SplitActionResult>('/api/core/measure', body)
}

/** 复样合批签收 / 航次收样单接口封装。业务失败后端仍返回 HTTP 200 + { ok:false }。 */
import { request } from './client'
import type { ReceiptApiResponse, ReceiptSheet } from '@/data/types'

async function postJson<T = ReceiptApiResponse>(path: string, body: Record<string, unknown>): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  return (await response.json()) as T
}

async function getJson<T>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) throw new Error(`收样接口返回 ${response.status}`)
  return (await response.json()) as T
}

/** 航次收样单：逐管去向 + 收样组 + 独立收样数 + 收样责任。 */
export async function loadReceiptSheet(voyage: string): Promise<ReceiptSheet> {
  const data = await getJson<ReceiptApiResponse<ReceiptSheet>>(`/api/receipts/sheet/${encodeURIComponent(voyage)}`)
  if (!data.ok || !data.sheet) throw new Error(data.message || '航次收样单读取失败')
  return data.sheet
}

/** 复样合批签收（同一申请重复提交由后端按指纹/幂等键去重）。 */
export function submitBatchReceipt(body: Record<string, unknown>): Promise<ReceiptApiResponse> {
  return postJson('/api/receipts/batch', body)
}

/** 岸上实验员拆分错挂复样：把 R 管从错挂主样拆回真正主样。 */
export function splitReplicate(body: Record<string, unknown>): Promise<ReceiptApiResponse> {
  return postJson('/api/receipts/split', body)
}

/** 收样责任继续处理：拆分澄清后核对并补签收。 */
export function continueResponsibility(
  responsibilityId: number,
  body: Record<string, unknown>,
): Promise<ReceiptApiResponse> {
  return postJson(`/api/receipts/responsibilities/${responsibilityId}/continue`, body)
}

/** 航次详情页发出完成请求：核对收样单并移交未清责任。 */
export function completeVoyageWithReceipt(
  voyageRef: string | number,
  body: Record<string, unknown> = {},
): Promise<ReceiptApiResponse> {
  return postJson(`/api/receipts/voyage/${encodeURIComponent(String(voyageRef))}/complete`, body)
}

export async function listResponsibilities(voyage: string): Promise<ReceiptResponsibilityLite[]> {
  const data = await getJson<ReceiptApiResponse<ReceiptResponsibilityLite>>(
    `/api/receipts/responsibilities?voyage=${encodeURIComponent(voyage)}&open=true`,
  )
  return data.items ?? []
}

export type ReceiptResponsibilityLite = {
  id: number
  voyage: string
  group_key: string
  main_code: string
  tube_codes: string[]
  reason: string
  status: string
  owner: string
}

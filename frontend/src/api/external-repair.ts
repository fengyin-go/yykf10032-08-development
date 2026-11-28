/**
 * 外委修理分批验收接口封装。
 * 通用列表/登记仍走 backend-service，本文件只对接部件级返修凭证、付款与结案核对。
 */
import { request } from './client'

const BASE = '/api/external-repair'

export type HistoryStep = {
  时间: string
  动作: string
  从状态: string
  到状态: string
  操作人: string
  备注: string
}

export type AcceptanceCredential = {
  round: number
  凭证号: string
  验收结论: string
  验收人员: string
  验收时间: string
}

export type RepairItem = {
  item_id: number
  部件编号: string
  部件名称: string
  修理费用: number
  voucher_no: string
  status: string
  round: number
  acceptance: AcceptanceCredential[]
  paid_amount: number
  payment_status: string
  refund_status: string
  refund_amount: number
  history: HistoryStep[]
}

export type PaymentLine = {
  item_id: number
  部件名称: string
  凭证号: string
  金额: number
  快照状态: string
  本次实付: number
  结算结果: string
  应付金额?: number
}

export type PaymentRequest = {
  request_id: string
  amount: number
  status: string
  提交人: string
  提交时间: string
  支付时间: string
  lines: PaymentLine[]
  实付合计?: number
  备注?: string
  原申请金额?: number
  剔除金额?: number
  剔除说明?: string
}

export type MoneySummary = {
  报价合计: number
  当前应付: number
  累计实付: number
  待退款: number
  已退款: number
}

export type RepairOrderDetail = {
  id: number
  status: string
  委外设备: string
  故障描述: string
  委外厂商: string
  关联故障?: string
  送修日期: string
  预计取回: string
  修理报价: string
  验收结论: string
  备注说明: string
  items: RepairItem[]
  payment_requests: PaymentRequest[]
  money_summary: MoneySummary
  payable_lines: PaymentLine[]
}

export type ClosureView = {
  order_id: number
  委外厂商: string
  qualified_parts: { item_id: number; 部件名称: string; 凭证号: string; status: string; round: number }[]
  pending_parts: { item_id: number; 部件名称: string; 凭证号: string; status: string; round: number }[]
  all_qualified: boolean
}

export type FaultClosure = {
  fault_id: string
  fault_exists: boolean
  can_close: boolean
  orders: ClosureView[]
  pending_parts: { item_id: number; 部件名称: string; 凭证号: string; status: string; round: number; order_id: number }[]
  message: string
}

export type ActionResponse = { ok: boolean; message: string; entry?: Record<string, unknown> }

async function post(path: string, body: Record<string, unknown> = {}): Promise<ActionResponse> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  return (await response.json()) as ActionResponse
}

export async function fetchOrderDetail(orderId: number): Promise<RepairOrderDetail> {
  const response = await request(`${BASE}/orders/${orderId}/detail`)
  if (!response.ok) throw new Error('外委修理详情读取失败')
  return (await response.json()) as RepairOrderDetail
}

export async function fetchPayable(orderId: number): Promise<{ ok: boolean; lines: PaymentLine[]; summary: MoneySummary }> {
  const response = await request(`${BASE}/orders/${orderId}/payable`)
  if (!response.ok) throw new Error('应付明细读取失败')
  return (await response.json()) as { ok: boolean; lines: PaymentLine[]; summary: MoneySummary }
}

export async function addRepairItem(
  orderId: number,
  values: { 部件名称: string; 部件编号?: string; 修理费用: number | string; 操作人?: string },
): Promise<ActionResponse> {
  return post(`${BASE}/orders/${orderId}/items`, values)
}

export function signItem(orderId: number, itemId: number): Promise<ActionResponse> {
  return post(`${BASE}/orders/${orderId}/items/${itemId}/sign`)
}

export function acceptItem(orderId: number, itemId: number, conclusion = ''): Promise<ActionResponse> {
  return post(`${BASE}/orders/${orderId}/items/${itemId}/accept`, { conclusion })
}

export function rejectItem(orderId: number, itemId: number, conclusion = ''): Promise<ActionResponse> {
  return post(`${BASE}/orders/${orderId}/items/${itemId}/reject`, { conclusion })
}

export function returnItem(orderId: number, itemId: number, remark = ''): Promise<ActionResponse> {
  return post(`${BASE}/orders/${orderId}/items/${itemId}/return`, { remark })
}

export function reacceptItem(orderId: number, itemId: number, conclusion = ''): Promise<ActionResponse> {
  return post(`${BASE}/orders/${orderId}/items/${itemId}/reaccept`, { conclusion })
}

export function registerRefund(orderId: number, itemId: number): Promise<ActionResponse> {
  return post(`${BASE}/orders/${orderId}/items/${itemId}/refund`)
}

export function createPayment(orderId: number, amount: number): Promise<ActionResponse> {
  return post(`${BASE}/orders/${orderId}/payments`, { amount })
}

export function confirmPayment(orderId: number, requestId: string): Promise<ActionResponse> {
  return post(`${BASE}/orders/${orderId}/payments/${requestId}/confirm`)
}

export function timeoutPayment(orderId: number, requestId: string): Promise<ActionResponse> {
  return post(`${BASE}/orders/${orderId}/payments/${requestId}/timeout`)
}

export function retryPayment(orderId: number): Promise<ActionResponse> {
  return post(`${BASE}/orders/${orderId}/payments/retry`)
}

export async function fetchFaultClosure(faultId: string): Promise<FaultClosure> {
  const response = await request(`${BASE}/faults/${encodeURIComponent(faultId)}/closure`)
  if (!response.ok) throw new Error('故障结案核对读取失败')
  return (await response.json()) as FaultClosure
}

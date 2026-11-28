<template>
  <section class="page er-detail">
    <header class="page-head">
      <div>
        <h2>外委修理详情 · 委外单 #{{ orderId }}</h2>
        <p class="page-desc">
          分批验收以部件返修凭证为准：拆件签收、验收合格、退回厂商的去向逐件留痕；
          付款只认真实有效的合格部件，已实付金额与退款全程可查。
        </p>
      </div>
      <div class="page-actions">
        <RouterLink class="btn" :to="`/${MODULE_KEY}`">返回委外单列表</RouterLink>
        <button class="btn" type="button" @click="reload">刷新详情</button>
      </div>
    </header>

    <div v-if="detail" class="detail-body">
      <article class="info-card">
        <h3>委外单信息</h3>
        <dl class="info-grid">
          <div><dt>委外设备</dt><dd>{{ detail.委外设备 }}</dd></div>
          <div><dt>委外厂商</dt><dd>{{ detail.委外厂商 }}</dd></div>
          <div><dt>关联故障</dt><dd>{{ detail.关联故障 || '—' }}</dd></div>
          <div><dt>单据状态</dt><dd>
            <span class="status-tag" :data-status="detail.status">{{ detail.status }}</span>
          </dd></div>
          <div><dt>送修日期</dt><dd>{{ detail.送修日期 }}</dd></div>
          <div><dt>预计取回</dt><dd>{{ detail.预计取回 }}</dd></div>
          <div class="span-2"><dt>故障描述</dt><dd>{{ detail.故障描述 }}</dd></div>
        </dl>
      </article>

      <article class="money-card">
        <h3>金额台账（从外委修理详情页核对本次实付与退款）</h3>
        <div class="stat-row">
          <div v-for="(value, label) in detail.money_summary" :key="label" class="stat-card">
            <span class="stat-label">{{ label }}</span>
            <strong class="stat-value" :class="moneyClass(label)">{{ value }} 元</strong>
          </div>
        </div>
        <p v-if="detail.money_summary.待退款 > 0" class="warn-text">
          存在待退款 {{ detail.money_summary.待退款 }} 元：实付金额不会被退回动作删除，请在对应部件上登记退款。
        </p>
      </article>

      <article class="panel">
        <div class="panel-head">
          <h3>分批验收部件（返修凭证）</h3>
          <button class="btn primary" type="button" @click="openItemForm">登记拆件</button>
        </div>
        <table class="data-table">
          <thead>
            <tr>
              <th>返修凭证</th>
              <th>部件</th>
              <th>修理费用</th>
              <th>当前状态</th>
              <th>验收轮次</th>
              <th>实付/退款</th>
              <th>状态流转</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in detail.items" :key="item.item_id" :data-status="item.status">
              <td>{{ item.voucher_no }}</td>
              <td>{{ item.部件名称 }}<br /><small>{{ item.部件编号 }}</small></td>
              <td>{{ item.修理费用 }} 元</td>
              <td><span class="status-tag" :data-status="item.status">{{ item.status }}</span></td>
              <td>第 {{ item.round }} 轮</td>
              <td>
                实付 {{ item.paid_amount }} 元（{{ item.payment_status }}）<br />
                <small :class="item.refund_status === '待退款' ? 'warn-text' : ''">
                  退款：{{ item.refund_status }}
                  <template v-if="item.refund_amount > 0">（{{ item.refund_amount }} 元）</template>
                </small>
              </td>
              <td>
                <ol class="history-list">
                  <li v-for="(step, idx) in item.history" :key="idx">
                    <small>{{ step.时间 }} · {{ step.动作 }}：{{ step.从状态 }} → {{ step.到状态 }}</small>
                    <small v-if="step.备注" class="history-remark">{{ step.备注 }}</small>
                  </li>
                </ol>
              </td>
              <td class="row-actions action-cell">
                <button v-if="item.status === '待签收'" class="link" type="button"
                        @click="run(() => signItem(orderId, item.item_id), '拆件签收')">拆件签收</button>
                <button v-if="item.status === '已签收'" class="link" type="button"
                        @click="run(() => acceptItem(orderId, item.item_id), '验收合格')">验收合格</button>
                <button v-if="item.status === '已签收'" class="link danger" type="button"
                        @click="run(() => rejectItem(orderId, item.item_id, promptText('不合格结论')), '验收不合格')">
                  验收不合格
                </button>
                <button v-if="returnable(item.status)" class="link danger" type="button"
                        @click="run(() => returnItem(orderId, item.item_id, promptText('退回原因')), '退回厂商')">
                  退回厂商
                </button>
                <button v-if="item.status === '返修中'" class="link" type="button"
                        @click="run(() => reacceptItem(orderId, item.item_id, promptText('二次验收结论', '二次验收合格')), '二次验收')">
                  二次验收
                </button>
                <button v-if="item.refund_status === '待退款'" class="link danger" type="button"
                        @click="run(() => registerRefund(orderId, item.item_id), '登记退款')">登记退款</button>
                <span v-if="!hasAction(item)" class="muted">无可用操作</span>
              </td>
            </tr>
            <tr v-if="!detail.items.length">
              <td colspan="8" class="empty-state">暂无拆件登记，先登记厂商返还的部件返修凭证</td>
            </tr>
          </tbody>
        </table>
      </article>

      <article class="panel">
        <div class="panel-head">
          <h3>付款请求</h3>
          <form class="inline-form" @submit.prevent="submitPayment">
            <input v-model.number="paymentAmount" type="number" min="0" step="0.01" placeholder="付款金额" required />
            <button class="btn primary" type="submit">提交付款请求</button>
            <button class="btn" type="button" @click="loadPayable">查看当前应付</button>
          </form>
        </div>
        <p v-if="payableLines.length" class="payable-hint">
          当前可付：
          <span v-for="line in payableLines" :key="line.item_id">
            「{{ line.部件名称 }}」{{ line.应付金额 }} 元（{{ line.凭证号 }}）；
          </span>
        </p>
        <p v-else class="muted">当前没有验收合格且未结清的部件，退回部件不能凭旧验收凭证计入应付。</p>
        <table class="data-table">
          <thead>
            <tr>
              <th>请求号</th><th>金额</th><th>状态</th><th>提交时间</th>
              <th>部件明细与结算结果</th><th>剔除/备注</th><th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="req in detail.payment_requests" :key="req.request_id">
              <td>{{ req.request_id }}</td>
              <td>
                {{ req.amount }} 元
                <small v-if="req.原申请金额 !== undefined && req.原申请金额 !== req.amount" class="warn-text">
                  （原申请 {{ req.原申请金额 }} 元）
                </small>
              </td>
              <td><span class="status-tag" :data-status="req.status">{{ req.status }}</span></td>
              <td><small>{{ req.提交时间 }}</small></td>
              <td>
                <ul class="line-list">
                  <li v-for="line in req.lines" :key="line.item_id">
                    {{ line.部件名称 }}：申请 {{ line.金额 }} 元，实付 {{ line.本次实付 }} 元
                    <small v-if="line.结算结果">（{{ line.结算结果 }}）</small>
                  </li>
                  <li v-if="!req.lines.length" class="muted">无合格部件计入，本请求不产生付款</li>
                </ul>
              </td>
              <td>
                <small v-if="req.剔除金额" class="warn-text">剔除 {{ req.剔除金额 }} 元：{{ req.剔除说明 }}</small>
                <small v-if="req.备注">{{ req.备注 }}</small>
                <small v-if="req.实付合计 !== undefined">本次实付合计 {{ req.实付合计 }} 元</small>
              </td>
              <td class="row-actions action-cell">
                <button v-if="req.status === '在途'" class="link" type="button"
                        @click="run(() => confirmPayment(orderId, req.request_id), '确认支付')">确认支付</button>
                <button v-if="req.status === '在途'" class="link danger" type="button"
                        @click="run(() => timeoutPayment(orderId, req.request_id), '标记超时')">标记超时</button>
                <span v-if="req.status !== '在途'" class="muted">—</span>
              </td>
            </tr>
            <tr v-if="!detail.payment_requests.length">
              <td colspan="7" class="empty-state">暂无付款请求</td>
            </tr>
          </tbody>
        </table>
        <div class="retry-row">
          <button class="btn" type="button" @click="run(() => retryPayment(orderId), '超时重发')">
            超时请求重发（按当前合格部件重算应付）
          </button>
        </div>
      </article>

      <article class="panel">
        <div class="panel-head">
          <h3>故障上报结案核对</h3>
          <form class="inline-form" @submit.prevent="checkClosure">
            <input v-model="faultId" placeholder="故障单ID，如 1" required />
            <button class="btn primary" type="button" @click="checkClosure">核对结案资格</button>
          </form>
        </div>
        <div v-if="closure" class="closure-box" :class="closure.can_close ? 'ok' : 'pending'">
          <p><strong>{{ closure.can_close ? '具备结案资格' : '暂不能结案' }}</strong>：{{ closure.message }}</p>
          <div v-for="view in closure.orders" :key="view.order_id" class="closure-order">
            <p>委外单 #{{ view.order_id }}（{{ view.委外厂商 }}）</p>
            <p class="ok-text">可结案部件：
              <span v-for="p in view.qualified_parts" :key="p.item_id">
                「{{ p.部件名称 }}」{{ p.凭证号 }}（第{{ p.round }}轮验收合格）；
              </span>
              <span v-if="!view.qualified_parts.length" class="muted">无</span>
            </p>
            <p class="warn-text">仍挂单部件：
              <span v-for="p in view.pending_parts" :key="p.item_id">
                「{{ p.部件名称 }}」{{ p.凭证号 }}（{{ p.status }}）；
              </span>
              <span v-if="!view.pending_parts.length" class="muted">无</span>
            </p>
          </div>
        </div>
      </article>
    </div>

    <div v-if="showItemForm" class="modal-backdrop" @click.self="showItemForm = false">
      <form class="modal" @submit.prevent="submitItem">
        <h3>登记拆件返修凭证</h3>
        <label class="create-field"><span>部件名称 *</span>
          <input v-model="itemForm.部件名称" required placeholder="如：回流阀门" />
        </label>
        <label class="create-field"><span>部件编号</span>
          <input v-model="itemForm.部件编号" placeholder="留空自动生成" />
        </label>
        <label class="create-field"><span>修理费用（元）*</span>
          <input v-model.number="itemForm.修理费用" type="number" min="0" step="0.01" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showItemForm = false">取消</button>
          <button class="btn primary" type="submit">确认登记</button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span v-if="message" :class="messageOk ? 'ok-text' : 'error-text'">{{ message }}</span>
      <span>返修凭证与付款台账均保留历史记录，退回动作不删除已结算金额</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  acceptItem,
  addRepairItem,
  confirmPayment,
  createPayment,
  fetchFaultClosure,
  fetchOrderDetail,
  fetchPayable,
  reacceptItem,
  registerRefund,
  rejectItem,
  returnItem,
  retryPayment,
  signItem,
  timeoutPayment,
  type ActionResponse,
  type FaultClosure,
  type PaymentLine,
  type RepairOrderDetail,
} from '@/api/external-repair'

const MODULE_KEY = 'external_repair'
const props = defineProps<{ orderId: number }>()
const orderId = props.orderId

const detail = ref<RepairOrderDetail | null>(null)
const payableLines = ref<PaymentLine[]>([])
const message = ref('')
const messageOk = ref(true)
const paymentAmount = ref<number | null>(null)
const showItemForm = ref(false)
const itemForm = ref({ 部件名称: '', 部件编号: '', 修理费用: 0 })
const faultId = ref('')
const closure = ref<FaultClosure | null>(null)

const RETURNABLE = ['已签收', '验收合格', '验收不合格']

function returnable(status: string): boolean {
  return RETURNABLE.includes(status)
}

function hasAction(item: { status: string; refund_status: string }): boolean {
  return item.status === '待签收' || item.status === '已签收' || item.status === '返修中'
    || returnable(item.status) || item.refund_status === '待退款'
}

function moneyClass(label: string): string {
  if (label === '待退款' || label === '已退款') return 'warn-text'
  if (label === '累计实付' || label === '当前应付') return 'ok-text'
  return ''
}

function promptText(label: string, fallback = ''): string {
  return window.prompt(label, fallback) ?? fallback
}

function flash(result: ActionResponse): void {
  messageOk.value = result.ok
  message.value = result.message
}

async function run(action: () => Promise<ActionResponse>, label: string): Promise<void> {
  try {
    const result = await action()
    flash(result)
    if (result.ok) {
      await reload()
    }
  } catch (error) {
    messageOk.value = false
    message.value = `${label}失败：${error instanceof Error ? error.message : '请求未送达'}`
  }
}

function openItemForm(): void {
  itemForm.value = { 部件名称: '', 部件编号: '', 修理费用: 0 }
  showItemForm.value = true
}

async function submitItem(): Promise<void> {
  const result = await addRepairItem(orderId, { ...itemForm.value })
  flash(result)
  if (result.ok) {
    showItemForm.value = false
    await reload()
  }
}

async function submitPayment(): Promise<void> {
  if (paymentAmount.value === null) return
  const amount = Number(paymentAmount.value)
  await run(() => createPayment(orderId, amount), '提交付款请求')
  paymentAmount.value = null
}

async function loadPayable(): Promise<void> {
  try {
    const data = await fetchPayable(orderId)
    payableLines.value = data.lines
  } catch (error) {
    messageOk.value = false
    message.value = error instanceof Error ? error.message : '应付明细读取失败'
  }
}

async function checkClosure(): Promise<void> {
  if (!faultId.value.trim()) return
  try {
    closure.value = await fetchFaultClosure(faultId.value.trim())
  } catch (error) {
    messageOk.value = false
    message.value = error instanceof Error ? error.message : '结案核对失败'
  }
}

async function reload(): Promise<void> {
  detail.value = await fetchOrderDetail(orderId)
  payableLines.value = detail.value.payable_lines
  if (detail.value.关联故障 && !faultId.value) {
    faultId.value = detail.value.关联故障
  }
}

onMounted(reload)
</script>

<style scoped>
.detail-body { display: flex; flex-direction: column; gap: 14px; }
.info-card,
.money-card,
.panel { background: #fff; border: 1px solid var(--border); border-radius: 8px; padding: 14px 16px; }
.info-card h3,
.money-card h3,
.panel h3 { margin: 0 0 10px; font-size: 15px; }
.info-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin: 0; }
.info-grid .span-2 { grid-column: span 2; }
.info-grid dt { font-size: 12px; color: var(--muted); }
.info-grid dd { margin: 2px 0 0; font-size: 13px; }
.panel-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
.inline-form { display: flex; gap: 8px; align-items: center; }
.inline-form input { border: 1px solid var(--border); border-radius: 6px; padding: 6px 10px; width: 150px; }
.status-tag { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; background: #eef2ff; color: #3730a3; }
.status-tag[data-status='返修中'],
.status-tag[data-status='已超时'] { background: #fef3c7; color: #92400e; }
.status-tag[data-status='验收合格'],
.status-tag[data-status='已支付'] { background: #dcfce7; color: #166534; }
.status-tag[data-status='验收不合格'] { background: #fee2e2; color: #991b1b; }
.history-list { margin: 0; padding-left: 16px; max-width: 320px; }
.history-list li { margin-bottom: 4px; }
.history-remark { display: block; color: var(--muted); }
.action-cell { white-space: nowrap; }
.link.danger { color: #b42318; }
.muted { color: var(--muted); }
.warn-text { color: #b45309; }
.ok-text { color: #166534; }
.line-list { margin: 0; padding-left: 16px; }
.line-list li { margin-bottom: 4px; }
.payable-hint { font-size: 13px; background: #f8fafc; border-radius: 6px; padding: 8px 10px; }
.retry-row { margin-top: 10px; text-align: right; }
.closure-box { border-radius: 8px; padding: 10px 14px; font-size: 13px; }
.closure-box.ok { background: #f0fdf4; border: 1px solid #bbf7d0; }
.closure-box.pending { background: #fffbeb; border: 1px solid #fde68a; }
.closure-order { border-top: 1px dashed var(--border); padding-top: 6px; margin-top: 6px; }
</style>

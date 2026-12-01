<template>
  <section class="page pending-slip-detail" :data-slip-id="slipId">
    <router-link class="back-link" to="/funding-review">← 返回资金复核入口</router-link>
    <router-link
      v-if="fromReport"
      class="back-link"
      :to="`/report/${reportId ?? sourceReportId}/funding`"
      style="margin-left: 12px;"
    >
      ← 返回年度报告汇总
    </router-link>

    <div v-if="loading" class="loading">待核详情加载中…</div>
    <div v-else-if="errorMessage" class="notice error" data-testid="detail-error">{{ errorMessage }}</div>

    <template v-else-if="slip">
      <header class="page-head">
        <div>
          <h2>
            <span class="tag danger" data-testid="slip-no">{{ slip.slip_no }}</span>
            拨付差错待核联
          </h2>
          <p class="page-desc">
            对应原凭证：<strong>{{ slip.voucher_no ?? slip.voucher?.资金编号 }}</strong>
            （{{ slip.voucher?.资金来源 ?? slip.voucher_source }}）·
            使用项目：{{ slip.voucher?.使用项目 ?? slip.project ?? '—' }}
          </p>
        </div>
        <span class="tag" :class="statusTagClass(slip.status)" data-testid="detail-status">{{ slip.status }}</span>
      </header>

      <p v-if="notice" class="notice" :class="noticeKind" data-testid="detail-notice">{{ notice }}</p>

      <!-- 原待核原因：永久保留 -->
      <section class="cross-section">
        <h3>坏项与原待核原因</h3>
        <dl class="kv-grid">
          <div>
            <dt>登记的拨付金额（无法解析）</dt>
            <dd data-testid="original-raw">{{ slip.original_raw_amount }}</dd>
          </div>
          <div>
            <dt>手写面额参考（不作合计依据）</dt>
            <dd>{{ slip.original_amount_hint_wan != null ? `${slip.original_amount_hint_wan} 万元` : '—' }}</dd>
          </div>
          <div>
            <dt>坏项类型</dt>
            <dd>{{ exceptionLabel(slip.exception_type) }}</dd>
          </div>
          <div>
            <dt>开立时间</dt>
            <dd>{{ slip.first_found_at }}</dd>
          </div>
        </dl>
        <div class="reason-box" data-testid="original-reason">
          <strong>原待核原因：</strong>{{ slip.original_reason }}
        </div>
        <p class="page-desc">
          该异常原因在历次核对版本中保留；异常金额不会按 0 元审定，只有财务就原凭证补正并经核准的小数金额才能进入可发布合计。
        </p>
      </section>

      <!-- 更正凭据列表（同号去重） -->
      <section class="cross-section">
        <h3>更正凭据与核准记录</h3>
        <table class="data-table" v-if="slip.corrections?.length">
          <thead>
            <tr>
              <th>更正凭据编号（同号）</th>
              <th class="num">更正金额(万元)</th>
              <th>凭据说明</th>
              <th>提交人/时间</th>
              <th>状态/核准</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="corr in slip.corrections" :key="corr.id" :data-testid="`correction-${corr.id}`">
              <td>{{ corr.correction_no }}</td>
              <td class="num">{{ corr.amount_decimal }}</td>
              <td>{{ corr.credential }}</td>
              <td>{{ corr.submitter }}<br /><span class="page-desc">{{ corr.submitted_at }}</span></td>
              <td>
                <span class="tag" :class="corrStatusClass(corr.status)">{{ corr.status }}</span>
                <div v-if="corr.approver" class="page-desc">{{ corr.approver }} · {{ corr.approved_at }}</div>
              </td>
              <td class="row-actions">
                <button
                  v-if="corr.status === '待核准'"
                  class="btn small primary"
                  :data-testid="`approve-correction-${corr.id}`"
                  type="button"
                  :disabled="busy"
                  @click="approve(corr.id)"
                >
                  核准更正
                </button>
                <button
                  v-if="corr.status === '待核准'"
                  class="btn small danger"
                  :data-testid="`reject-correction-${corr.id}`"
                  type="button"
                  :disabled="busy"
                  @click="reject(corr.id)"
                >
                  驳回
                </button>
                <span v-if="corr.status === '已核准' && !slip.resolved" class="page-desc">待重送核对</span>
                <span v-if="slip.resolved" class="tag ok">已计入最终核对</span>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-else class="empty-state">还没有更正凭据，财务可在下方就原凭证提交补正。</p>

        <!-- 提交更正表单 -->
        <form class="analysis-form" data-testid="correction-form" @submit.prevent="submitCorrection">
          <label>
            更正金额（万元·小数）
            <input v-model="form.amount" data-testid="correction-amount" placeholder="如 12.01" required />
          </label>
          <label>
            更正凭据编号（同号提交只记一次）
            <input v-model="form.correctionNo" data-testid="correction-no" placeholder="如 GZ-FIN-2026-001" />
          </label>
          <label style="min-width: 220px;">
            更正凭据说明
            <input v-model="form.credential" data-testid="correction-credential" placeholder="原手工凭证补正凭据/附件号" />
          </label>
          <label>
            提交人
            <input v-model="form.submitter" data-testid="correction-submitter" />
          </label>
          <button class="btn primary" data-testid="submit-correction" type="submit" :disabled="busy">
            {{ busy ? '提交中…' : '提交更正' }}
          </button>
        </form>
      </section>

      <!-- 核准后重送核对 -->
      <section class="cross-section" v-if="slip.latest_correction?.status === '已核准'">
        <h3>更正已核准 · 重送拨付汇总核对</h3>
        <p class="page-desc">
          重送后将按「核准更正金额 + 范围内其他已核凭证」重新合计（本范围应为 12.01 + 0.01 = 12.02 万元），
          并生成新核对版本；本联原异常原因与旧版本有效合计继续保留。
        </p>
        <button class="btn primary" data-testid="resend-check" type="button" :disabled="busy" @click="resend">
          {{ busy ? '重送中…' : '重送核对并查看最终金额' }}
        </button>
        <router-link
          v-if="sourceReportId"
          class="btn"
          :to="`/report/${sourceReportId}/funding`"
          style="margin-left: 8px;"
        >
          打开年度报告汇总
        </router-link>
      </section>

      <!-- 处理时间线 -->
      <section class="cross-section">
        <h3>待核联处理轨迹</h3>
        <ul class="mini-timeline" data-testid="slip-history">
          <li v-for="(event, idx) in slip.history ?? []" :key="idx">
            <span class="tl-time">{{ event.at }}</span>
            <strong>{{ event.action }}</strong>
            <span class="tag muted" style="margin: 0 6px;">{{ event.actor }}</span>
            <div class="page-desc">{{ event.detail }}</div>
          </li>
        </ul>
        <h3 style="margin-top:14px;">历次核对观察（当时有效合计）</h3>
        <table class="data-table" v-if="slip.check_observations?.length">
          <thead><tr><th>核对版本</th><th>核对单号</th><th>时间</th><th class="num">当时有效合计(万元)</th></tr></thead>
          <tbody>
            <tr v-for="obs in slip.check_observations" :key="obs.check_id" :data-testid="`observation-${obs.version}`">
              <td>v{{ obs.version }}</td>
              <td>{{ obs.check_no }}</td>
              <td>{{ obs.at }}</td>
              <td class="num">{{ obs.valid_total_wan }}</td>
            </tr>
          </tbody>
        </table>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'

import {
  approveCorrection,
  loadSlip,
  rejectCorrection,
  recheckReport,
  runFundingCheck,
  submitCorrection as postCorrection,
} from '@/api/backend-service'

const route = useRoute()
const slipId = Number(route.params.slipId)
const fromReport = computed(() => route.query.from === 'report')
const reportId = computed(() => (route.query.report ? Number(route.query.report) : undefined))
const sourceReportId = ref<number | null>(null)

const loading = ref(true)
const busy = ref(false)
const errorMessage = ref('')
const notice = ref('')
const noticeKind = ref<'info' | 'success' | 'warn' | 'error'>('info')
const slip = ref<Record<string, any> | null>(null)

const form = reactive({
  amount: '',
  correctionNo: '',
  credential: '',
  submitter: '财务',
})

function statusTagClass(status: string): string {
  if (status === '已核正') return 'ok'
  if (status === '更正待核准' || status === '已核准待重送') return 'warn'
  if (status === '更正被驳回') return 'danger'
  return 'danger'
}

function corrStatusClass(status: string): string {
  if (status === '已核准') return 'ok'
  if (status === '已驳回') return 'danger'
  return 'warn'
}

function exceptionLabel(type: string): string {
  return ({ AMOUNT_UNPARSEABLE: '拨付金额无法解析' } as Record<string, string>)[type] ?? type
}

async function reload(message = '', kind: 'info' | 'success' | 'warn' | 'error' = 'success') {
  loading.value = true
  errorMessage.value = ''
  try {
    const result = await loadSlip(slipId)
    slip.value = result.slip
    sourceReportId.value = reportId.value ?? null
    if (message) {
      notice.value = message
      noticeKind.value = kind
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '待核详情读取失败'
  } finally {
    loading.value = false
  }
}

async function submitCorrection() {
  busy.value = true
  notice.value = ''
  try {
    const result = await postCorrection(slipId, {
      correctionNo: form.correctionNo.trim() || undefined,
      amount: form.amount.trim(),
      credential: form.credential.trim() || undefined,
      submitter: form.submitter.trim() || '财务',
    })
    form.amount = ''
    form.correctionNo = ''
    form.credential = ''
    await reload(result.message, result.duplicate ? 'warn' : 'success')
  } catch (error) {
    notice.value = error instanceof Error ? error.message : '更正提交失败'
    noticeKind.value = 'error'
  } finally {
    busy.value = false
  }
}

async function approve(correctionId: number) {
  busy.value = true
  notice.value = ''
  try {
    const result = await approveCorrection(correctionId, '资金复核')
    await reload(result.message)
  } catch (error) {
    notice.value = error instanceof Error ? error.message : '核准失败'
    noticeKind.value = 'error'
  } finally {
    busy.value = false
  }
}

async function reject(correctionId: number) {
  busy.value = true
  notice.value = ''
  try {
    const result = await rejectCorrection(correctionId, '凭据不符，退回财务补正')
    await reload(result.message)
  } catch (error) {
    notice.value = error instanceof Error ? error.message : '驳回失败'
    noticeKind.value = 'error'
  } finally {
    busy.value = false
  }
}

async function resend() {
  busy.value = true
  notice.value = ''
  try {
    let totalText = ''
    if (reportId.value) {
      // 从年度报告汇总进入：按原报告核对范围重送（含同范围的其他已核凭证，如 0.01 万元独立凭证）
      const result = await recheckReport(reportId.value, '更正通过后从待核详情重送报告核对')
      totalText = result.funding?.valid_total_text ?? result.check?.valid_total_text ?? ''
    } else {
      const ids = slip.value?.funding_id != null ? [Number(slip.value.funding_id)] : undefined
      const result = await runFundingCheck({
        scopeIds: ids,
        note: '更正通过后从待核详情重送核对',
        actor: '编制员',
      })
      totalText = result.reconciliation?.valid_total_text ?? result.check?.valid_total_text ?? ''
    }
    await reload(`重送核对完成：核对范围可核合计 ${totalText} 万元；原待核原因与历次有效合计已保留`)
  } catch (error) {
    notice.value = error instanceof Error ? error.message : '重送核对失败'
    noticeKind.value = 'error'
  } finally {
    busy.value = false
  }
}

onMounted(() => void reload())
</script>

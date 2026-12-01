<template>
  <section class="page funding-review" data-module="funding-review">
    <header class="page-head">
      <div>
        <h2>资金复核 · 拨付差错待核联与本期资金分卷</h2>
        <p class="page-desc">
          修复后的拨付汇总把无法解析的拨付金额登记为<span class="tag danger">拨付差错待核联</span>，
          有效凭证继续可核；更正同号去重、核准后才进入合计；分卷可先签仅覆盖已核凭证的部分。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="refresh-review" type="button" :disabled="loading" @click="() => reloadAll()">刷新</button>
        <router-link class="btn primary" to="/report">去年度报告汇总核对</router-link>
      </div>
    </header>

    <div v-if="loading" class="loading">加载中…</div>
    <div v-else-if="errorMessage" class="notice error" data-testid="review-error">{{ errorMessage }}</div>

    <template v-else>
      <p v-if="notice" class="notice" :class="noticeKind" data-testid="review-notice">{{ notice }}</p>

      <div class="stat-row">
        <article class="stat-card">
          <span class="stat-label">当前可核拨付合计（万元）</span>
          <strong class="stat-value" data-testid="review-valid-total">{{ reconciliation?.valid_total_text ?? '—' }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">待核联（在办）</span>
          <strong class="stat-value" data-testid="review-open-slips">{{ openSlips.length }} 张</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">待核更正拟正金额（万元）</span>
          <strong class="stat-value">{{ reconciliation?.pending_proposed_total_wan ?? '—' }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">已签发资金分卷</span>
          <strong class="stat-value" data-testid="review-volumes">{{ volumes.length }} 个</strong>
        </article>
      </div>

      <!-- 资金复核入口：拨付差错待核联 -->
      <section class="cross-section">
        <h3>拨付差错待核联 · 资金复核队列</h3>
        <p v-if="!slips.length" class="empty-state">暂无待核联，全部拨付金额均可解析、可合计。</p>
        <article
          v-for="slip in slips"
          :key="slip.id"
          class="slip-card"
          :class="{ 'is-bad': slip.open }"
          :data-testid="`review-slip-${slip.id}`"
        >
          <div style="display:flex; justify-content:space-between; gap:8px; align-items:center; flex-wrap:wrap;">
            <strong>
              <span class="tag danger">{{ slip.slip_no }}</span>
              {{ slip.voucher_no }} · 原金额「{{ slip.original_raw_amount }}」
            </strong>
            <span class="tag" :class="statusTagClass(slip.status)" data-testid="review-slip-status">{{ slip.status }}</span>
          </div>
          <div class="reason-box">{{ slip.original_reason }}</div>
          <div class="row-actions" style="margin-top:6px;">
            <router-link class="btn small primary" :data-testid="`review-open-detail-${slip.id}`" :to="`/funding/pending/${slip.id}`">
              打开待核详情 / 提交更正
            </router-link>
            <button
              v-if="slip.latest_correction?.status === '待核准'"
              class="btn small"
              :data-testid="`review-approve-${slip.latest_correction.id}`"
              type="button"
              :disabled="busyId === slip.latest_correction.id"
              @click="approve(slip.latest_correction.id)"
            >
              核准更正 {{ slip.latest_correction.amount_decimal }} 万元（{{ slip.latest_correction.correction_no }}）
            </button>
            <router-link
              v-if="slip.status === '已核正'"
              class="btn small"
              :to="`/funding/pending/${slip.id}`"
            >
              查看已办结留痕
            </router-link>
          </div>
        </article>
      </section>

      <!-- 财务视角：本期整卷还有哪些款项待补 -->
      <section class="cross-section" data-testid="pending-supplement-section">
        <h3>财务核清：本期整卷待补款项</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>待核联</th>
              <th>资金编号</th>
              <th>坏项原因</th>
              <th>已送更正</th>
              <th>状态</th>
              <th>办理</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in supplementRows" :key="item.slip_id" :data-testid="`supplement-${item.slip_id}`">
              <td>{{ item.slip_no }}</td>
              <td>{{ item.voucher_no }}</td>
              <td>{{ truncate(item.original_reason, 46) }}</td>
              <td>
                <span v-if="item.correction_no">{{ item.correction_no }} · {{ item.proposed_amount_wan ?? item.amount }} 万元</span>
                <span v-else class="tag warn">待财务补正</span>
              </td>
              <td><span class="tag" :class="statusTagClass(item.status)">{{ item.status }}</span></td>
              <td>
                <router-link class="link" :to="`/funding/pending/${item.slip_id}`">就原凭证补正</router-link>
              </td>
            </tr>
            <tr v-if="!supplementRows.length">
              <td colspan="6" class="empty-state">本期整卷款项均已核清，无待补项。</td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 编制端：本期资金分卷审定签发 -->
      <section class="cross-section" data-testid="volume-sign-section">
        <h3>编制端 · 本期资金分卷审定签发</h3>
        <div class="notice info">
          坏项补正与签发同时到达时，可先预检：存在待核坏项也能签发<strong>仅覆盖已核凭证</strong>的分卷
          （例如 0.01 万元独立凭证先签给项目组当天对账）；坏项保留在待核联、不按 0 元计入，
          更正核准并重送后再形成最终 12.02 万元的新版本。已签分卷固定签发当时的取数版本。
        </div>
        <form class="analysis-form" @submit.prevent="runPreview">
          <label>
            分卷标题
            <input v-model="volumeForm.title" data-testid="volume-title" placeholder="2026年第1期资金分卷" />
          </label>
          <label style="min-width: 260px;">
            核对范围资金单 ID（逗号分隔，留空=全部）
            <input v-model="volumeForm.scopeIdsText" data-testid="volume-scope" placeholder="如 12,13（只含两笔时填两笔ID）" />
          </label>
          <button class="btn" data-testid="volume-preview-btn" type="submit" :disabled="busy">预检分卷覆盖</button>
          <button class="btn" data-testid="run-check-btn" type="button" :disabled="busy" @click="runCheck">执行核对并留档</button>
          <button class="btn primary" data-testid="volume-sign-btn" type="button" :disabled="busy" @click="signVolume">
            {{ busy ? '处理中…' : '签发仅覆盖已核凭证的分卷' }}
          </button>
        </form>

        <div v-if="previewResult" class="slip-card" data-testid="volume-preview-result">
          <h4 style="margin:0 0 8px;">预检结果（{{ previewResult.title }}）</h4>
          <p class="notice success" data-testid="volume-preview-total">
            可签覆盖 {{ previewResult.covered.length }} 笔，合计 <strong>{{ previewResult.covered_total_text }}</strong> 万元：
          </p>
          <table class="data-table">
            <thead><tr><th>资金编号</th><th class="num">金额(万元)</th><th>依据</th><th>凭据</th></tr></thead>
            <tbody>
              <tr v-for="c in previewResult.covered" :key="c.funding_id">
                <td>{{ c.voucher_no }}</td>
                <td class="num">{{ c.amount_decimal ?? c.amount_wan }}</td>
                <td><span class="tag" :class="c.basis === '更正凭据' ? 'warn' : 'info'">{{ c.basis }}</span></td>
                <td>{{ c.basis_no ?? '—' }}</td>
              </tr>
            </tbody>
          </table>
          <p class="notice warn" v-if="previewResult.excluded_count">
            排除待核坏项 {{ previewResult.excluded_count }} 张（不按 0 元计入）：
            <span v-for="(e, i) in previewResult.excluded_pending" :key="e.slip_id">
              <span class="tag danger" style="margin:2px;">{{ e.voucher_no }}：{{ truncate(e.original_reason, 30) }}</span>{{ i < previewResult.excluded_pending.length - 1 ? ' ' : '' }}
            </span>
          </p>
        </div>
      </section>

      <!-- 已签发分卷 -->
      <section class="cross-section">
        <h3>已签发资金分卷（固定取数版本）</h3>
        <p v-if="!volumes.length" class="empty-state">尚未签发分卷。</p>
        <article v-for="vol in volumes" :key="vol.id" class="slip-card" :data-testid="`volume-card-${vol.id}`">
          <div style="display:flex; justify-content:space-between; gap:8px; align-items:center; flex-wrap:wrap;">
            <strong>
              <span class="tag info">{{ vol.volume_no }}</span>
              {{ vol.title }}
            </strong>
            <span class="tag ok">{{ vol.status }}</span>
          </div>
          <dl class="kv-grid">
            <div><dt>签发人/时间</dt><dd>{{ vol.signer }} · {{ vol.signed_at }}</dd></div>
            <div><dt>取数版本</dt><dd>{{ vol.check_no }}（v{{ vol.check_version }}）</dd></div>
            <div><dt>覆盖已核凭证</dt><dd>{{ vol.covered_count }} 笔 / <strong data-testid="volume-covered-total">{{ vol.covered_total_text }} 万元</strong></dd></div>
            <div><dt>排除待核坏项</dt><dd>{{ vol.excluded_count }} 张（保留待核）</dd></div>
          </dl>
          <details data-testid="volume-detail">
            <summary class="link">查看分卷覆盖凭证与排除坏项</summary>
            <table class="data-table" style="margin-top:8px;">
              <thead><tr><th>覆盖凭证</th><th class="num">金额(万元)</th><th>依据</th><th>凭据编号</th></tr></thead>
              <tbody>
                <tr v-for="c in vol.covered" :key="c.funding_id">
                  <td>{{ c.voucher_no }}</td>
                  <td class="num">{{ c.amount_decimal ?? c.amount_wan }}</td>
                  <td>{{ c.basis }}</td>
                  <td>{{ c.basis_no ?? '—' }}</td>
                </tr>
              </tbody>
            </table>
            <div v-for="e in vol.excluded_pending" :key="e.slip_id" class="reason-box">
              未纳入：{{ e.voucher_no }}（{{ e.slip_no }}）— {{ e.original_reason }}
            </div>
          </details>
        </article>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  approveCorrection,
  createVolume,
  loadFundingReconciliation,
  loadSlips,
  loadVolumes,
  previewVolume as fetchPreview,
  runFundingCheck,
} from '@/api/backend-service'

const loading = ref(true)
const busy = ref(false)
const busyId = ref<number | null>(null)
const errorMessage = ref('')
const notice = ref('')
const noticeKind = ref<'info' | 'success' | 'warn' | 'error'>('info')

const reconciliation = ref<Record<string, any> | null>(null)
const slips = ref<Record<string, any>[]>([])
const volumes = ref<Record<string, any>[]>([])
const previewResult = ref<Record<string, any> | null>(null)

const volumeForm = reactive({ title: '2026年第1期资金分卷', scopeIdsText: '' })

const openSlips = computed(() => slips.value.filter((s) => s.open))
const supplementRows = computed(() =>
  slips.value
    .filter((s) => s.open || s.status === '已核正')
    .map((s) => ({
      slip_id: s.id,
      slip_no: s.slip_no,
      voucher_no: s.voucher_no ?? s.voucher?.资金编号,
      original_reason: s.original_reason,
      status: s.status,
      correction_no: s.latest_correction?.correction_no,
      proposed_amount_wan: s.latest_correction?.amount_decimal,
      amount: s.latest_correction?.amount_wan,
    })),
)

function truncate(text: string, len: number): string {
  return text.length > len ? `${text.slice(0, len)}…` : text
}

function statusTagClass(status: string): string {
  if (status === '已核正') return 'ok'
  if (status === '更正待核准' || status === '已核准待重送') return 'warn'
  return 'danger'
}

function parseScopeIds(): number[] | undefined {
  const text = volumeForm.scopeIdsText.trim()
  if (!text) return undefined
  return text.split(/[,，\s]+/).filter(Boolean).map((v) => Number(v)).filter((v) => Number.isInteger(v))
}

async function reloadAll(message = '', kind: 'info' | 'success' | 'warn' | 'error' = 'success') {
  loading.value = true
  errorMessage.value = ''
  try {
    const [rec, slipRes, volRes] = await Promise.all([
      loadFundingReconciliation(),
      loadSlips(),
      loadVolumes(),
    ])
    reconciliation.value = rec.reconciliation
    slips.value = slipRes.slips ?? []
    volumes.value = volRes.volumes ?? []
    if (message) {
      notice.value = message
      noticeKind.value = kind
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '资金复核数据读取失败'
  } finally {
    loading.value = false
  }
}

async function runPreview() {
  busy.value = true
  notice.value = ''
  try {
    const result = await fetchPreview({ title: volumeForm.title || undefined, scopeIds: parseScopeIds() })
    previewResult.value = result.preview
    notice.value = result.message
    noticeKind.value = 'info'
  } catch (error) {
    notice.value = error instanceof Error ? error.message : '预检失败'
    noticeKind.value = 'error'
  } finally {
    busy.value = false
  }
}

async function signVolume() {
  busy.value = true
  notice.value = ''
  try {
    const result = await createVolume({
      title: volumeForm.title || undefined,
      scopeIds: parseScopeIds(),
      signer: '编制组',
    })
    previewResult.value = null
    notice.value = result.message
    noticeKind.value = 'success'
    await reloadAll()
  } catch (error) {
    notice.value = error instanceof Error ? error.message : '分卷签发失败'
    noticeKind.value = 'error'
  } finally {
    busy.value = false
  }
}

async function runCheck() {
  busy.value = true
  notice.value = ''
  try {
    const result = await runFundingCheck({
      scopeIds: parseScopeIds(),
      note: '资金复核入口执行核对并留档',
      actor: '资金复核',
    })
    const total = result.reconciliation?.valid_total_text ?? result.check?.valid_total_text ?? '—'
    const pending = result.reconciliation?.open_slip_count ?? result.check?.pending_count ?? 0
    notice.value = `核对版本 ${result.check?.check_no ?? ''} 已留档：可核合计 ${total} 万元，在办待核联 ${pending} 张`
    noticeKind.value = 'success'
    await reloadAll()
  } catch (error) {
    notice.value = error instanceof Error ? error.message : '核对失败'
    noticeKind.value = 'error'
  } finally {
    busy.value = false
  }
}

async function approve(correctionId: number) {
  busyId.value = correctionId
  notice.value = ''
  try {
    const result = await approveCorrection(correctionId, '资金复核')
    notice.value = result.message
    noticeKind.value = 'success'
    await reloadAll()
  } catch (error) {
    notice.value = error instanceof Error ? error.message : '核准失败'
    noticeKind.value = 'error'
  } finally {
    busyId.value = null
  }
}

onMounted(() => void reloadAll())
</script>

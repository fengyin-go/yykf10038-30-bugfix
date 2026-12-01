<template>
  <section class="page report-funding-summary" :data-report-id="reportId">
    <router-link class="back-link" :to="`/report`">← 返回年度报告列表</router-link>
    <header class="page-head">
      <div>
        <h2>年度报告汇总 · 拨付资金核对</h2>
        <p class="page-desc">
          报告「{{ report?.报告年份 ?? reportId }} · {{ report?.报告类型 ?? '' }}」使用与资金使用同一份拨付汇总；
          无法解析的拨付金额进入<span class="tag danger">拨付差错待核联</span>，有效凭证继续可核。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="recheck-report" type="button" :disabled="busy" @click="recheck">
          {{ busy ? '核对中…' : '更正重送核对' }}
        </button>
        <button class="btn primary" data-testid="publish-report" type="button" :disabled="busy || published" @click="publish">
          {{ published ? '报告已发布' : '审定发布报告' }}
        </button>
      </div>
    </header>

    <div v-if="loading" class="loading">加载中…</div>
    <div v-else-if="errorMessage" class="notice error" data-testid="summary-error">{{ errorMessage }}</div>

    <template v-else-if="funding">
      <div class="stat-row">
        <article class="stat-card">
          <span class="stat-label">核对拨付笔数</span>
          <strong class="stat-value" data-testid="funding-count">{{ funding.counts?.funding ?? funding.total }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">可核合计（万元·小数金额）</span>
          <strong class="stat-value" data-testid="valid-total">{{ funding.valid_total_text ?? funding.allocated }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">拨付差错待核联</span>
          <strong class="stat-value" data-testid="pending-count">{{ funding.open_slip_count ?? 0 }} 张</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">待核更正拟正金额（万元）</span>
          <strong class="stat-value" data-testid="pending-proposed">{{ funding.pending_proposed_total_wan ?? '—' }}</strong>
        </article>
      </div>

      <p v-if="notice" class="notice" :class="noticeKind" data-testid="action-notice">{{ notice }}</p>

      <!-- 拨付凭证逐笔核对 -->
      <section class="cross-section">
        <h3>同一份拨付汇总 · 逐笔凭证</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>资金编号</th>
              <th>原始拨付金额</th>
              <th>解析结果</th>
              <th class="num">有效金额(万元)</th>
              <th>采用依据</th>
              <th>状态</th>
              <th>待核联</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in funding.items ?? []" :key="item.funding_id" :data-testid="`funding-item-${item.funding_id}`">
              <td>{{ item.资金编号 ?? `#${item.funding_id}` }}</td>
              <td>{{ displayRaw(item.raw_amount) }}</td>
              <td>
                <span v-if="item.parseable" class="tag ok">可解析</span>
                <span v-else class="tag danger" :title="item.parse_reason">无法解析</span>
              </td>
              <td class="num" data-testid="item-effective">{{ item.effective_amount_decimal ?? '—' }}</td>
              <td>
                <span v-if="item.basis" class="tag" :class="item.basis === '更正凭据' ? 'warn' : 'info'">
                  {{ item.basis }}{{ item.basis_no ? `：${item.basis_no}` : '' }}
                </span>
                <span v-else class="tag muted">未计入</span>
              </td>
              <td>{{ item.status }}</td>
              <td>
                <router-link
                  v-if="item.slip_id"
                  class="link"
                  :data-testid="`goto-slip-${item.slip_id}`"
                  :to="`/funding/pending/${item.slip_id}`"
                >
                  查看待核联
                </router-link>
                <span v-else>—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 拨付差错待核联：指出坏项并进入详情 -->
      <section class="cross-section" data-testid="slip-section">
        <h3>拨付差错待核联（坏项待核，不按 0 元审定）</h3>
        <p v-if="!(funding.slips ?? []).length" class="empty-state">本期核对范围内没有待核坏项，全部拨付金额可核。</p>
        <article
          v-for="slip in funding.slips ?? []"
          :key="slip.id"
          class="slip-card"
          :class="{ 'is-bad': slip.open }"
          :data-testid="`slip-card-${slip.id}`"
        >
          <div style="display:flex; justify-content:space-between; gap:8px; align-items:center; flex-wrap:wrap;">
            <strong>
              <span class="tag danger">{{ slip.slip_no }}</span>
              {{ slip.kind }} · 原凭证 {{ slip.voucher_no ?? slip.voucher?.资金编号 }}
            </strong>
            <span class="tag" :class="statusTagClass(slip.status)" data-testid="slip-status">{{ slip.status }}</span>
          </div>
          <div class="reason-box" data-testid="slip-reason">
            当时异常原因：{{ slip.original_reason }}
          </div>
          <dl class="kv-grid">
            <div><dt>登记原始金额</dt><dd>{{ displayRaw(slip.original_raw_amount) }}</dd></div>
            <div>
              <dt>最新更正</dt>
              <dd v-if="slip.latest_correction">
                {{ slip.latest_correction.correction_no }} · {{ slip.latest_correction.amount_decimal }} 万元
                （{{ slip.latest_correction.status }}）
              </dd>
              <dd v-else>财务尚未提交更正</dd>
            </div>
          </dl>
          <router-link
            class="btn small primary"
            :data-testid="`open-pending-${slip.id}`"
            :to="`/funding/pending/${slip.id}?from=report&report=${reportId}`"
          >
            进入待核详情页复核可发布金额
          </router-link>
        </article>
      </section>

      <!-- 旧核对版本：保留当时异常原因及有效合计 -->
      <section class="cross-section">
        <h3>核对版本留档（旧核对保留当时异常原因及有效合计）</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>版本</th>
              <th>核对单号</th>
              <th>类型</th>
              <th>时间</th>
              <th>操作人</th>
              <th class="num">当时有效合计(万元)</th>
              <th>当时待核原因</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="ver in [...(funding.check_versions ?? [])].reverse()" :key="ver.id" :data-testid="`check-version-${ver.version}`">
              <td>v{{ ver.version }}</td>
              <td>{{ ver.check_no }}</td>
              <td>{{ kindLabel(ver.kind) }}</td>
              <td>{{ ver.created_at }}</td>
              <td>{{ ver.actor ?? '—' }}</td>
              <td class="num">{{ ver.valid_total_text ?? ver.valid_total_wan }}</td>
              <td>
                <span v-for="(p, idx) in ver.pending ?? []" :key="idx" class="tag danger" style="margin:2px;">
                  {{ p.voucher_no }}：{{ truncate(p.original_reason, 34) }}
                </span>
                <span v-if="!(ver.pending ?? []).length" class="tag ok">无待核</span>
              </td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 发布依据：实际采用的拨付凭证与更正凭据 -->
      <section v-if="publishBasis" class="cross-section" data-testid="publish-basis">
        <h3>发布采用依据：实际采用的拨付凭证与更正凭据</h3>
        <div class="notice success">
          报告已于 {{ publishBasis.published_at }} 发布，归档核对版本 {{ publishBasis.check_no }}（v{{ publishBasis.version }}），
          可核合计 {{ publishBasis.valid_total_text }} 万元，采用凭据 {{ publishBasis.adopted_vouchers.length }} 笔。
        </div>
        <table class="data-table">
          <thead>
            <tr><th>资金编号</th><th class="num">采用金额(万元)</th><th>依据类型</th><th>凭据编号</th></tr>
          </thead>
          <tbody>
            <tr v-for="(a, idx) in publishBasis.adopted_vouchers" :key="idx" data-testid="adopted-voucher">
              <td>{{ a.voucher_no }}</td>
              <td class="num">{{ a.amount_decimal ?? a.amount_wan }}</td>
              <td><span class="tag" :class="a.basis === '更正凭据' ? 'warn' : 'info'">{{ a.basis }}</span></td>
              <td>{{ a.credential_no ?? '—' }}</td>
            </tr>
          </tbody>
        </table>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import { loadReportSummary, recheckReport, runAction } from '@/api/backend-service'

const route = useRoute()
const reportId = Number(route.params.reportId)

const loading = ref(true)
const busy = ref(false)
const errorMessage = ref('')
const notice = ref('')
const noticeKind = ref<'info' | 'success' | 'warn' | 'error'>('info')
const report = ref<Record<string, any> | null>(null)
const funding = ref<Record<string, any> | null>(null)
const published = computed(() => String(report.value?.status ?? '') === '已发布')
const publishBasis = computed(() => report.value?.funding_publish_basis ?? null)

function displayRaw(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  return String(value)
}

function truncate(text: string, len: number): string {
  return text.length > len ? `${text.slice(0, len)}…` : text
}

function statusTagClass(status: string): string {
  if (status === '已核正') return 'ok'
  if (status === '更正待核准' || status === '已核准待重送') return 'warn'
  if (status === '更正被驳回') return 'danger'
  return 'danger'
}

function kindLabel(kind: string): string {
  return ({
    report_summary: '报告汇总',
    manual_check: '核对留档',
    report_recheck: '更正重送核对',
    volume_sign: '分卷签发取数',
    report_publish: '发布归档',
  } as Record<string, string>)[kind] ?? kind
}

async function reload(showNotice = '') {
  loading.value = true
  errorMessage.value = ''
  try {
    const result = await loadReportSummary(reportId)
    report.value = result.summary?.report ?? null
    funding.value = result.summary?.modules_summary?.funding ?? null
    if (showNotice) {
      notice.value = showNotice
      noticeKind.value = 'success'
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '报告汇总读取失败'
  } finally {
    loading.value = false
  }
}

async function recheck() {
  busy.value = true
  notice.value = ''
  try {
    const result = await recheckReport(reportId, '编制员从年度报告汇总页发起更正重送核对')
    await reload(result.message || '重送核对完成')
  } catch (error) {
    notice.value = error instanceof Error ? error.message : '重送核对失败'
    noticeKind.value = 'error'
  } finally {
    busy.value = false
  }
}

async function publish() {
  busy.value = true
  notice.value = ''
  try {
    const result = await runAction('report', reportId, '审定发布')
    if (!result.ok) throw new Error(result.message)
    await reload(result.message)
  } catch (error) {
    notice.value = error instanceof Error ? error.message : '审定发布失败'
    noticeKind.value = 'error'
  } finally {
    busy.value = false
  }
}

onMounted(() => void reload())
</script>

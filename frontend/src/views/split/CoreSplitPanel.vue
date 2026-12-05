<template>
  <section class="split-panel" data-testid="split-panel">
    <div class="split-head">
      <div>
        <h3>芯样批量分样（送检 + 留样同批报送）</h3>
        <p class="split-hint">
          同一转运批次可逐根芯样同时安排「抗压试验（送检）」与「长期留样」，每个用途生成独立子样并回写材料取样待收清单；
          同批次重复提交按身份键核对，已接收子样保留原编号与接收编号。
        </p>
      </div>
      <div class="split-head-actions">
        <button class="btn" type="button" data-testid="split-fill-scenario" @click="fillScenario">
          填入 C11/C12 标准场景（各 100，两用途各 50）
        </button>
        <button class="btn ghost" type="button" data-testid="split-refresh" @click="reload">刷新台账</button>
      </div>
    </div>

    <div class="stat-row split-stats">
      <article class="stat-card"><span class="stat-label">转运批次</span><strong class="stat-value">{{ overview?.totals.批次数 ?? 0 }}</strong></article>
      <article class="stat-card"><span class="stat-label">独立子样</span><strong class="stat-value">{{ overview?.totals.子样数 ?? 0 }}</strong></article>
      <article class="stat-card"><span class="stat-label">实验室已接收</span><strong class="stat-value">{{ overview?.totals.已接收数 ?? 0 }}</strong></article>
      <article class="stat-card"><span class="stat-label">已收长度合计(mm)</span><strong class="stat-value">{{ fmt(overview?.totals.已收长度) }}</strong></article>
      <article class="stat-card"><span class="stat-label">待复核差额(mm)</span><strong class="stat-value warn">{{ fmt(overview?.totals.待复核差额) }}</strong></article>
      <article class="stat-card"><span class="stat-label">待补采长度(mm)</span><strong class="stat-value danger">{{ fmt(overview?.totals.待补采长度) }}</strong></article>
    </div>

    <form class="split-form" data-testid="split-form" @submit.prevent="submit">
      <div class="split-form-top">
        <label class="field">
          <span>转运批次号（同号重复提交即幂等重提）</span>
          <input v-model="form.batchNo" data-testid="split-batch-no" placeholder="留空自动生成；场景建议 YB-C11-C12" />
        </label>
        <label class="field narrow">
          <span>办事员</span>
          <input v-model="form.submitter" data-testid="split-submitter" placeholder="办事员" />
        </label>
        <label class="field narrow">
          <span>试验室编号</span>
          <input v-model="form.labNo" data-testid="split-lab" placeholder="材料试验室" />
        </label>
      </div>

      <div class="table-scroll">
        <table class="data-table line-table">
          <thead>
            <tr>
              <th style="width: 150px">上游芯样编号</th>
              <th style="width: 130px">实测可用长度(mm)</th>
              <th style="width: 170px">用途</th>
              <th style="width: 120px">需求长度(mm)</th>
              <th style="width: 120px">安排长度(mm)</th>
              <th style="width: 120px">该芯样合计预览</th>
              <th style="width: 60px"></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(line, index) in form.lines" :key="index" :data-testid="`split-line-${index}`">
              <td>
                <input v-model="line.core" :data-testid="`split-line-${index}-core`" list="core-options" placeholder="如 C11 / C12" />
              </td>
              <td><input v-model="line.measured" :data-testid="`split-line-${index}-measured`" inputmode="decimal" placeholder="100" /></td>
              <td>
                <select v-model="line.use" :data-testid="`split-line-${index}-use`">
                  <option v-for="use in USE_OPTIONS" :key="use" :value="use">{{ use }}（{{ use === USE_TEST ? '送检' : '留样' }}）</option>
                </select>
              </td>
              <td><input v-model="line.need" :data-testid="`split-line-${index}-need`" inputmode="decimal" placeholder="50" /></td>
              <td><input v-model="line.plan" :data-testid="`split-line-${index}-plan`" inputmode="decimal" placeholder="50" /></td>
              <td>
                <span :class="capClass(line.core)">{{ capPreview(line.core) }}</span>
              </td>
              <td>
                <button class="link danger-link" type="button" :data-testid="`split-line-${index}-remove`" @click="removeLine(index)">删除</button>
              </td>
            </tr>
          </tbody>
        </table>
        <datalist id="core-options">
          <option v-for="core in overview?.cores ?? []" :key="core.id" :value="core.芯样编号">
            {{ core.实测长度 ?? '长度未登记' }}mm
          </option>
        </datalist>
      </div>

      <div class="split-form-foot">
        <button class="btn" type="button" data-testid="split-add-line" @click="addLine">+ 增加一根芯样用途</button>
        <button class="btn" type="button" data-testid="split-c12-90" @click="applyC12Correction">把 C12 实测更正为 90mm</button>
        <button class="btn primary" type="submit" data-testid="split-submit" :disabled="submitting">
          {{ submitting ? '报送中…' : '报送分样（同时安排送检与留样）' }}
        </button>
      </div>
      <p v-if="notice" class="split-notice" :class="noticeKind" data-testid="split-message">{{ notice }}</p>
    </form>

    <h4 class="section-title">逐根芯样长度核对（留样 + 送检 ≤ 实测可用长度）</h4>
    <div class="table-scroll">
      <table class="data-table" data-testid="recon-table">
        <thead>
          <tr>
            <th>芯样</th><th>实测(mm)</th><th>需求合计</th><th>安排合计</th><th>已交接合计</th>
            <th>已收长度</th><th>待复核差额</th><th>待补采长度</th><th>剩余可交接</th><th>核对结论</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="rc in overview?.reconciliations ?? []" :key="rc.芯样编号" :data-testid="`recon-${rc.芯样编号}`">
            <td><strong>{{ rc.芯样编号 }}</strong></td>
            <td>{{ fmt(rc.实测长度) }}</td>
            <td>{{ fmt(rc.需求合计) }}</td>
            <td>{{ fmt(rc.安排合计) }}</td>
            <td>{{ fmt(rc.已交接合计) }}</td>
            <td>{{ fmt(rc.已收长度) }}</td>
            <td :class="{ 'warn-text': rc.待复核差额 > 0 }">{{ fmt(rc.待复核差额) }}</td>
            <td :class="{ 'danger-text': rc.待补采长度 > 0 }">{{ fmt(rc.待补采长度) }}</td>
            <td>{{ fmt(rc.剩余可交接) }}</td>
            <td><span class="badge" :class="reconBadge(rc.容量提示)">{{ rc.容量提示 }}</span></td>
          </tr>
          <tr v-if="!(overview?.reconciliations?.length)">
            <td colspan="10" class="empty-state">尚无分样记录，报送后此处逐根核对</td>
          </tr>
        </tbody>
      </table>
    </div>

    <h4 class="section-title">转运批次与子样台账（操作后自动回写材料取样待收清单）</h4>
    <div v-if="loading" class="empty-state">正在加载分样台账…</div>
    <div v-else-if="!overview?.batches.length" class="empty-state">还没有分样批次，请先在上方报送。</div>
    <article
      v-for="batch in overview?.batches ?? []"
      :key="batch.id"
      class="batch-card"
      :data-testid="`batch-card-${batch.批次号}`"
    >
      <header class="batch-head">
        <div>
          <strong data-testid="batch-no">{{ batch.批次号 }}</strong>
          <span class="badge" :class="batchBadge(batch.状态)">{{ batch.状态 }}</span>
          <span class="batch-meta">提交人：{{ batch.提交人 }}｜试验室：{{ batch.试验室编号 }}｜
            重提 {{ batch.重提次数 }} 次｜最近提交 {{ batch.最近提交时间 }}</span>
        </div>
        <details class="event-details">
          <summary>交接/操作记录（{{ batch.事件?.length ?? 0 }}）</summary>
          <ul class="event-list">
            <li v-for="(event, i) in batch.事件 ?? []" :key="i">
              <span class="event-time">{{ event.时间 }}</span>
              <span class="event-type">{{ event.类型 }}</span>
              <span>{{ event.内容 }}</span>
            </li>
          </ul>
        </details>
      </header>
      <div class="table-scroll">
        <table class="data-table sub-table">
          <thead>
            <tr>
              <th>子样编号（独立身份）</th><th>上游芯样</th><th>用途</th><th>需求/安排</th>
              <th>实测</th><th>交接回执/长度</th><th>接收编号/已收</th><th>差额/补采</th><th>状态与办理</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="sub in subsOf(batch.批次号)" :key="sub.id" :data-testid="`batch-sub-${sub.id}`">
              <td class="mono">{{ sub.子样编号 }}</td>
              <td>{{ sub.上游芯样编号 }}</td>
              <td>{{ sub.用途 }}</td>
              <td>{{ fmt(sub.需求长度) }} / {{ fmt(sub.安排长度) }}</td>
              <td>{{ fmt(sub.实测可用长度) }}</td>
              <td>
                <template v-if="sub.交接回执号">{{ sub.交接回执号 }}<br />{{ fmt(sub.交接长度) }}mm</template>
                <span v-else>—</span>
              </td>
              <td>
                <template v-if="sub.接收编号">{{ sub.接收编号 }}<br />已收 {{ fmt(sub.实收长度) }}mm</template>
                <span v-else>—</span>
              </td>
              <td>
                <span v-if="sub.复核状态 === '待复核'" class="warn-text">差额 {{ fmt(sub.待复核差额) }}</span>
                <span v-else-if="sub.待补采长度 > 0" class="danger-text">补采 {{ fmt(sub.待补采长度) }}</span>
                <span v-else>—</span>
              </td>
              <td><SubsampleActions :row="sub" @changed="onSubChanged" /></td>
            </tr>
          </tbody>
        </table>
      </div>
    </article>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import SubsampleActions from '@/components/SubsampleActions.vue'
import {
  USE_OPTIONS,
  USE_TEST,
  loadSplitOverview,
  submitSplit,
  type SplitOverview,
  type Subsample,
} from '@/api/split'

const emit = defineEmits<{ (event: 'changed'): void }>()

type LineForm = { core: string; measured: string; use: string; need: string; plan: string }
type SplitForm = { batchNo: string; submitter: string; labNo: string; lines: LineForm[] }

const overview = ref<SplitOverview | null>(null)
const loading = ref(false)
const submitting = ref(false)
const notice = ref('')
const noticeKind = ref<'ok' | 'err'>('ok')

const form = ref<SplitForm>({
  batchNo: '',
  submitter: '办事员',
  labNo: '材料试验室',
  lines: [emptyLine()],
})

function emptyLine(): LineForm {
  return { core: '', measured: '', use: USE_TEST, need: '50', plan: '50' }
}

function fmt(value: number | string | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—'
  const num = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(num) ? String(num) : String(value)
}

async function reload() {
  loading.value = true
  try {
    overview.value = await loadSplitOverview()
  } catch (error) {
    noticeKind.value = 'err'
    notice.value = error instanceof Error ? error.message : '分样台账读取失败'
  } finally {
    loading.value = false
  }
}

function fillScenario() {
  form.value = {
    batchNo: 'YB-C11-C12',
    submitter: '办事员',
    labNo: '材料试验室',
    lines: [
      { core: 'C11', measured: '100', use: USE_TEST, need: '50', plan: '50' },
      { core: 'C11', measured: '100', use: '长期留样', need: '50', plan: '50' },
      { core: 'C12', measured: '100', use: USE_TEST, need: '50', plan: '50' },
      { core: 'C12', measured: '100', use: '长期留样', need: '50', plan: '50' },
    ],
  }
  noticeKind.value = 'ok'
  notice.value = '已填入两根各 100mm 的标准场景：C11/C12 各安排 50 送检与 50 留样，共四个独立子样。'
}

function applyC12Correction() {
  for (const line of form.value.lines) {
    if (line.core.trim() === 'C12') line.measured = '90'
  }
  noticeKind.value = 'ok'
  notice.value = 'C12 两行实测长度已改为 90mm：两用途合计需求 100mm 超过 90mm，报送后交接将逐笔核验，超出用途需延后并登记待补采。'
}

function addLine() {
  form.value.lines.push(emptyLine())
}

function removeLine(index: number) {
  form.value.lines.splice(index, 1)
}

function coreTotals(core: string): { measured: number | null; need: number; plan: number } {
  const lines = form.value.lines.filter((l) => l.core.trim() === core.trim() && core.trim() !== '')
  const nums = (v: string) => {
    const n = Number(v)
    return Number.isFinite(n) && v.trim() !== '' ? n : null
  }
  const measuredValues = lines.map((l) => nums(l.measured)).filter((n): n is number => n !== null)
  return {
    measured: measuredValues.length ? Math.max(...measuredValues) : null,
    need: lines.reduce((sum, l) => sum + (nums(l.need) ?? 0), 0),
    plan: lines.reduce((sum, l) => sum + (nums(l.plan) ?? 0), 0),
  }
}

function capPreview(core: string): string {
  if (!core.trim()) return '—'
  const totals = coreTotals(core)
  if (totals.measured === null) return `安排合计 ${totals.plan}（未填实测）`
  const diff = totals.plan - totals.measured
  return diff > 1e-6 ? `合计 ${totals.plan} > ${totals.measured}，超 ${diff}` : `合计 ${totals.plan} ≤ ${totals.measured}`
}

function capClass(core: string): string {
  if (!core.trim()) return ''
  const totals = coreTotals(core)
  if (totals.measured !== null && totals.plan > totals.measured + 1e-6) return 'cap-over'
  return 'cap-ok'
}

function subsOf(batchNo: string): Subsample[] {
  return (overview.value?.subsamples ?? []).filter((s) => s.分样批次号 === batchNo)
}

function reconBadge(hint: string): string {
  if (hint.includes('超过') || hint.includes('异常')) return 'badge danger'
  if (hint.includes('延后')) return 'badge warn'
  if (hint === '长度平衡') return 'badge ok'
  return 'badge muted'
}

function batchBadge(status: string): string {
  if (status === '全部接收') return 'badge ok'
  if (status.includes('含延后')) return 'badge danger'
  if (status.includes('接收') || status.includes('交接')) return 'badge warn'
  return 'badge muted'
}

async function submit() {
  submitting.value = true
  notice.value = ''
  try {
    const items = form.value.lines
      .filter((l) => l.core.trim() && l.use.trim())
      .map((l) => ({
        芯样编号: l.core.trim(),
        用途: l.use.trim(),
        需求长度: l.need === '' ? 0 : Number(l.need),
        安排长度: l.plan === '' ? Number(l.need) : Number(l.plan),
        实测长度: l.measured === '' ? undefined : Number(l.measured),
      }))
    const result = await submitSplit({
      批次号: form.value.batchNo.trim() || undefined,
      提交人: form.value.submitter.trim() || '办事员',
      试验室编号: form.value.labNo.trim() || '材料试验室',
      items,
    })
    if (!result.ok) {
      noticeKind.value = 'err'
      notice.value = result.message
      return
    }
    noticeKind.value = 'ok'
    notice.value = result.message
    await reload()
    emit('changed')
  } catch (error) {
    noticeKind.value = 'err'
    notice.value = error instanceof Error ? error.message : '分样报送失败'
  } finally {
    submitting.value = false
  }
}

onMounted(reload)

async function onSubChanged() {
  await reload()
  emit('changed')
}
</script>

<style scoped>
.split-panel { margin: 14px 0 20px; padding: 16px; background: #fff; border: 1px solid var(--border); border-radius: 12px; }
.split-head { display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; flex-wrap: wrap; }
.split-head h3 { margin: 0 0 6px; font-size: 16px; }
.split-hint { margin: 0; color: var(--muted); font-size: 12.5px; line-height: 1.7; max-width: 760px; }
.split-head-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.split-stats { margin: 14px 0; }
.split-stats .stat-value.warn { color: #9a6200; }
.split-stats .stat-value.danger { color: #b42318; }
.split-form { border: 1px dashed var(--border); border-radius: 10px; padding: 12px; background: #fafbfc; }
.split-form-top { display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }
.field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); flex: 1; min-width: 220px; }
.field.narrow { flex: 0 0 160px; }
.field input, .line-table input, .line-table select { width: 100%; border: 1px solid var(--border); border-radius: 6px; padding: 6px 8px; font-size: 13px; background: #fff; }
.line-table { min-width: 860px; }
.line-table td { padding: 6px 8px; }
.cap-ok { color: #16703a; font-size: 12px; white-space: nowrap; }
.cap-over { color: #b42318; font-size: 12px; font-weight: 700; white-space: nowrap; }
.danger-link { color: #b42318; }
.split-form-foot { display: flex; gap: 10px; justify-content: flex-end; align-items: center; margin-top: 10px; flex-wrap: wrap; }
.split-notice { margin: 10px 0 0; font-size: 13px; line-height: 1.6; padding: 8px 12px; border-radius: 8px; }
.split-notice.ok { background: #e7f6ec; color: #16703a; }
.split-notice.err { background: #fdecea; color: #b42318; }
.section-title { margin: 18px 0 8px; font-size: 14px; }
.warn-text { color: #9a6200; font-weight: 600; }
.danger-text { color: #b42318; font-weight: 600; }
.badge { display: inline-block; font-size: 11px; padding: 2px 8px; border-radius: 999px; white-space: nowrap; }
.badge.ok { background: #e7f6ec; color: #16703a; }
.badge.warn { background: #fdf3e2; color: #9a6200; }
.badge.danger { background: #fdecea; color: #b42318; }
.badge.muted { background: #eef2f0; color: #50665e; }
.batch-card { border: 1px solid var(--border); border-radius: 10px; padding: 12px; margin-bottom: 12px; background: #fff; }
.batch-head { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; flex-wrap: wrap; margin-bottom: 8px; }
.batch-meta { color: var(--muted); font-size: 12px; margin-left: 8px; }
.event-details { font-size: 12px; color: var(--muted); max-width: 420px; }
.event-list { margin: 6px 0 0; padding-left: 18px; display: flex; flex-direction: column; gap: 4px; max-height: 220px; overflow: auto; }
.event-time { color: #8a978f; margin-right: 6px; font-family: monospace; }
.event-type { display: inline-block; min-width: 96px; color: #163e32; font-weight: 600; }
.sub-table { min-width: 1100px; }
.mono { font-family: monospace; font-size: 12px; }
</style>

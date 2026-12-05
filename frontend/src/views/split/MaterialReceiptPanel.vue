<template>
  <section class="receipt-panel" data-testid="material-receipt-panel">
    <div class="receipt-head">
      <div>
        <h3>芯样子样待收清单 · 分样交接回执核对</h3>
        <p class="receipt-hint">
          逐根分样结果已回写到下方材料取样清单（记录类别为「芯样子样」）。实验室按分样交接回执确认每个真实收到的子样，
          核对上游芯样编号、已收长度与待复核差额；容量不足未做的用途在此留下待补采数量依据。
        </p>
      </div>
      <button class="btn" type="button" data-testid="receipt-refresh" @click="reload">刷新核对</button>
    </div>

    <div class="stat-row receipt-stats">
      <article class="stat-card"><span class="stat-label">待交接</span><strong class="stat-value">{{ totals.待交接数 }}</strong></article>
      <article class="stat-card"><span class="stat-label">已交接·待接收</span><strong class="stat-value">{{ totals.已交接数 }}</strong></article>
      <article class="stat-card"><span class="stat-label">已接收子样</span><strong class="stat-value">{{ totals.已接收数 }}</strong></article>
      <article class="stat-card"><span class="stat-label">已收长度合计(mm)</span><strong class="stat-value ok">{{ fmt(totals.已收长度) }}</strong></article>
      <article class="stat-card"><span class="stat-label">待复核差额(mm)</span><strong class="stat-value warn">{{ fmt(totals.待复核差额) }}</strong></article>
      <article class="stat-card"><span class="stat-label">延后待补采(mm)</span><strong class="stat-value danger">{{ fmt(totals.待补采长度) }}</strong></article>
    </div>

    <div class="filter-tabs" role="tablist">
      <button
        v-for="tab in tabs"
        :key="tab.value"
        type="button"
        class="tab"
        :class="{ active: filter === tab.value }"
        :data-testid="`receipt-filter-${tab.value || 'all'}`"
        @click="filter = tab.value"
      >
        {{ tab.label }}（{{ countOf(tab.value) }}）
      </button>
    </div>

    <div class="table-scroll">
      <table class="data-table receipt-table" data-testid="receipt-table">
        <thead>
          <tr>
            <th>子样编号（独立身份）</th>
            <th>上游芯样编号</th>
            <th>分样批次</th>
            <th>用途</th>
            <th>需求/安排(mm)</th>
            <th>实测(mm)</th>
            <th>交接回执 / 交接长度</th>
            <th>接收编号 / 已收长度</th>
            <th>待复核差额</th>
            <th>待补采依据</th>
            <th>状态与确认</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="sub in filtered" :key="sub.id" :data-testid="`receipt-row-${sub.id}`" :data-state="String(sub.子样状态)">
            <td class="mono">{{ sub.子样编号 }}</td>
            <td><strong>{{ sub.上游芯样编号 }}</strong></td>
            <td class="mono small">{{ sub.分样批次号 }}</td>
            <td>{{ sub.用途 }}</td>
            <td>{{ fmt(sub.需求长度) }} / {{ fmt(sub.安排长度) }}</td>
            <td>{{ fmt(sub.实测可用长度) }}</td>
            <td>
              <template v-if="sub.交接回执号">
                <span class="mono small">{{ sub.交接回执号 }}</span><br />{{ fmt(sub.交接长度) }}mm
              </template>
              <span v-else class="muted">未交接</span>
            </td>
            <td>
              <template v-if="sub.接收编号">
                <span class="mono small">{{ sub.接收编号 }}</span><br />已收 {{ fmt(sub.实收长度) }}mm
                <span v-if="sub.接收人" class="muted small">／{{ sub.接收人 }}</span>
              </template>
              <span v-else class="muted">待接收</span>
            </td>
            <td>
              <span v-if="sub.复核状态 === '待复核'" class="warn-text">{{ fmt(sub.待复核差额) }}mm</span>
              <span v-else-if="sub.子样状态 === '已接收'" class="ok-text">0（已核对）</span>
              <span v-else class="muted">—</span>
            </td>
            <td class="basis-cell">
              <span v-if="sub.补采依据" :title="sub.补采依据" class="basis-text" data-testid="makeup-basis">
                待补采 {{ fmt(sub.待补采长度) }}mm：{{ sub.补采依据 }}
              </span>
              <span v-else class="muted">—</span>
            </td>
            <td><SubsampleActions :row="sub" @changed="reload" /></td>
          </tr>
          <tr v-if="!filtered.length">
            <td colspan="11" class="empty-state">当前筛选下没有芯样子样；请先在「芯样采集」页报送批量分样。</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-if="errorMessage" class="error-text" data-testid="receipt-error">{{ errorMessage }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import SubsampleActions from '@/components/SubsampleActions.vue'
import { loadSplitOverview, type SplitOverview, type Subsample } from '@/api/split'

const emit = defineEmits<{ (event: 'changed'): void }>()

const overview = ref<SplitOverview | null>(null)
const errorMessage = ref('')
const filter = ref('')

const tabs = [
  { label: '全部', value: '' },
  { label: '待交接', value: '待交接' },
  { label: '已交接待接收', value: '已交接' },
  { label: '已接收', value: '已接收' },
  { label: '已延后待补采', value: '已延后' },
]

const totals = computed(() => overview.value?.totals ?? {
  批次数: 0, 子样数: 0, 待交接数: 0, 已交接数: 0, 已接收数: 0, 已延后续数: 0,
  已收长度: 0, 交接长度: 0, 待复核差额: 0, 待补采长度: 0,
})

const subsamples = computed<Subsample[]>(() => overview.value?.subsamples ?? [])

const filtered = computed(() =>
  filter.value ? subsamples.value.filter((s) => s.子样状态 === filter.value) : subsamples.value,
)

function countOf(state: string): number {
  if (!state) return subsamples.value.length
  return subsamples.value.filter((s) => s.子样状态 === state).length
}

function fmt(value: number | string | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—'
  const num = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(num) ? String(num) : String(value)
}

async function reload() {
  errorMessage.value = ''
  try {
    overview.value = await loadSplitOverview()
    emit('changed')
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '子样待收清单读取失败'
  }
}

onMounted(reload)
</script>

<style scoped>
.receipt-panel { margin: 14px 0 20px; padding: 16px; background: #fff; border: 1px solid var(--border); border-radius: 12px; }
.receipt-head { display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; flex-wrap: wrap; }
.receipt-head h3 { margin: 0 0 6px; font-size: 16px; }
.receipt-hint { margin: 0; color: var(--muted); font-size: 12.5px; line-height: 1.7; max-width: 820px; }
.receipt-stats { margin: 14px 0 10px; }
.stat-value.ok { color: #16703a; }
.stat-value.warn { color: #9a6200; }
.stat-value.danger { color: #b42318; }
.filter-tabs { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }
.tab { border: 1px solid var(--border); background: #fff; border-radius: 999px; padding: 5px 14px; font-size: 12.5px; cursor: pointer; color: #50665e; }
.tab.active { background: #175849; border-color: #175849; color: #fff; font-weight: 600; }
.receipt-table { min-width: 1280px; }
.mono { font-family: monospace; font-size: 12px; }
.small { font-size: 11.5px; }
.muted { color: var(--muted); }
.warn-text { color: #9a6200; font-weight: 600; }
.ok-text { color: #16703a; }
.basis-cell { max-width: 260px; }
.basis-text { display: block; font-size: 11.5px; color: #7a4a00; line-height: 1.5; max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.error-text { margin-top: 8px; }
</style>

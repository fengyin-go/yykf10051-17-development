<template>
  <div class="sub-actions" :data-testid="`sub-actions-${row.id}`">
    <template v-if="row.子样状态 === '待交接'">
      <button
        class="btn mini primary"
        type="button"
        :data-testid="`handover-${row.id}`"
        :disabled="busy !== ''"
        @click="doHandover()"
      >
        {{ busy === 'handover' ? '办理中…' : '形成交接回执' }}
      </button>
      <button class="btn mini ghost" type="button" :data-testid="`defer-open-${row.id}`" @click="toggleDefer">
        延后·登记补采
      </button>
      <div v-if="showDefer" class="inline-form" data-testid="defer-form">
        <input
          v-model="deferReason"
          :data-testid="`defer-reason-${row.id}`"
          placeholder="延后原因（如实测 90mm 不足两用途各 50）"
        />
        <button class="btn mini" type="button" :data-testid="`defer-confirm-${row.id}`" :disabled="busy === 'defer'" @click="doDefer">
          确认延后
        </button>
        <button class="btn mini ghost" type="button" @click="showDefer = false">取消</button>
      </div>
    </template>

    <template v-else-if="row.子样状态 === '已交接'">
      <div class="receive-line">
        <input
          v-model="actualLength"
          class="len-input"
          :data-testid="`receive-length-${row.id}`"
          :placeholder="`实收长度，默认 ${fmt(row.交接长度)}`"
          inputmode="decimal"
        />
        <button
          class="btn mini primary"
          type="button"
          :data-testid="`receive-${row.id}`"
          :disabled="busy !== ''"
          @click="doReceive()"
        >
          {{ busy === 'receive' ? '确认中…' : '实验室确认接收' }}
        </button>
      </div>
    </template>

    <template v-else-if="row.子样状态 === '已接收'">
      <span class="receipt-no" :data-testid="`receipt-no-${row.id}`">接收编号 {{ row.接收编号 }}</span>
      <span v-if="row.复核状态 === '待复核'" class="badge warn">待复核差额 {{ fmt(row.待复核差额) }}mm</span>
      <span v-else class="badge ok">长度已核对</span>
    </template>

    <template v-else-if="row.子样状态 === '已延后'">
      <span class="badge danger" :data-testid="`deferred-badge-${row.id}`">延后·待补采 {{ fmt(row.待补采长度) }}mm</span>
    </template>

    <p v-if="notice" class="action-notice" :class="noticeKind" data-testid="sub-action-notice">{{ notice }}</p>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'

import { confirmReceipt, deferSubsample, formHandover, type Subsample } from '@/api/split'

const props = defineProps<{ row: Subsample }>()
const emit = defineEmits<{ (event: 'changed'): void }>()

const busy = ref('')
const notice = ref('')
const noticeKind = ref<'ok' | 'err'>('ok')
const showDefer = ref(false)
const deferReason = ref('')
const actualLength = ref('')

function fmt(value: number | string | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—'
  const num = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(num) ? String(num) : String(value)
}

function showNotice(kind: 'ok' | 'err', text: string) {
  noticeKind.value = kind
  notice.value = text
}

async function doHandover() {
  busy.value = 'handover'
  notice.value = ''
  try {
    const result = await formHandover(props.row.id)
    if (!result.ok) {
      showNotice('err', result.message)
      return
    }
    showNotice('ok', result.message)
    emit('changed')
  } catch (error) {
    showNotice('err', error instanceof Error ? error.message : '交接失败')
  } finally {
    busy.value = ''
  }
}

async function doReceive() {
  busy.value = 'receive'
  notice.value = ''
  try {
    const body = actualLength.value.trim() ? { 实收长度: actualLength.value } : {}
    const result = await confirmReceipt(props.row.id, body)
    if (!result.ok) {
      showNotice('err', result.message)
      return
    }
    actualLength.value = ''
    showNotice('ok', result.message)
    emit('changed')
  } catch (error) {
    showNotice('err', error instanceof Error ? error.message : '接收确认失败')
  } finally {
    busy.value = ''
  }
}

function toggleDefer() {
  showDefer.value = !showDefer.value
  if (showDefer.value && !deferReason.value) {
    deferReason.value = `芯样 ${props.row.上游芯样编号} 实测 ${fmt(props.row.实测可用长度)}mm，不足以同时满足两种用途各 50mm`
  }
}

async function doDefer() {
  busy.value = 'defer'
  notice.value = ''
  try {
    const result = await deferSubsample(props.row.id, { 原因: deferReason.value })
    if (!result.ok) {
      showNotice('err', result.message)
      return
    }
    showDefer.value = false
    showNotice('ok', result.message)
    emit('changed')
  } catch (error) {
    showNotice('err', error instanceof Error ? error.message : '延后登记失败')
  } finally {
    busy.value = ''
  }
}
</script>

<style scoped>
.sub-actions { display: flex; flex-direction: column; gap: 6px; align-items: flex-start; min-width: 220px; }
.btn.mini { padding: 3px 9px; font-size: 12px; border-radius: 5px; }
.inline-form { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; width: 100%; }
.inline-form input, .len-input { border: 1px solid var(--border); border-radius: 5px; padding: 4px 8px; font-size: 12px; width: 150px; }
.receive-line { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
.receipt-no { font-size: 12px; color: #163e32; font-weight: 600; }
.badge { display: inline-block; font-size: 11px; padding: 2px 8px; border-radius: 999px; white-space: nowrap; }
.badge.ok { background: #e7f6ec; color: #16703a; }
.badge.warn { background: #fdf3e2; color: #9a6200; }
.badge.danger { background: #fdecea; color: #b42318; }
.action-notice { margin: 0; font-size: 12px; line-height: 1.5; max-width: 320px; }
.action-notice.ok { color: #16703a; }
.action-notice.err { color: #b42318; }
</style>

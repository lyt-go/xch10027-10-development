<template>
  <section class="voy-receipt-panel" data-testid="voyage-receipt-panel">
    <header class="rp-head">
      <div class="rp-title">
        <h3>航次收样单 · 完成请求核对</h3>
        <p>在航次详情页发出完成请求时，用航次收样单核对实际接受的样品；拆分未清楚的管不强行签收，登记收样责任由责任人结航后继续处理。</p>
      </div>
      <div class="rp-voyage">
        <label class="rp-field">
          <span>选择航次</span>
          <select v-model="voyageRef" data-testid="voyage-select" @change="load">
            <option v-for="v in voyages" :key="String(v.id)" :value="String(v['航次编号'] ?? v.id)">
              {{ v['航次编号'] }}（{{ v.status }}）
            </option>
          </select>
        </label>
        <button class="btn primary" data-testid="voyage-receipt-load" type="button" :disabled="loading || !voyageRef" @click="load">
          {{ loading ? '核对中…' : '核对航次收样单' }}
        </button>
      </div>
    </header>

    <div v-if="banner" class="rp-banner" :class="bannerOk ? 'ok' : 'err'" data-testid="voyage-complete-banner">
      {{ banner }}
    </div>

    <div v-if="sheet" class="rp-chips">
      <article class="chip" data-testid="voy-chip-tubes"><span>实际到样管数</span><strong>{{ summary.tube_count }}</strong></article>
      <article class="chip good"><span>已签收管</span><strong>{{ summary.signed_tube_count }}</strong></article>
      <article class="chip" data-testid="voy-chip-groups"><span>独立收样组（主+复计1）</span><strong>{{ summary.independent_receipt_count }}</strong></article>
      <article class="chip good"><span>已交接组</span><strong>{{ summary.accepted_group_count }}/{{ summary.group_count }}</strong></article>
      <article v-if="summary.conflict_group_count" class="chip warn"><span>拆分冲突组</span><strong>{{ summary.conflict_group_count }}</strong></article>
      <article v-if="summary.open_responsibility_count" class="chip warn" data-testid="voy-chip-resp"><span>结航待处理责任</span><strong>{{ summary.open_responsibility_count }}</strong></article>
    </div>

    <div class="rp-action-bar">
      <label class="rp-field rp-operator">
        <span>完成请求操作人</span>
        <input v-model="operator" data-testid="voyage-complete-operator" placeholder="航次负责人" />
      </label>
      <button
        class="btn primary"
        data-testid="voyage-complete"
        type="button"
        :disabled="busy || !voyageRef"
        @click="doComplete"
      >
        发出完成请求（核对收样单并移交责任）
      </button>
      <button class="btn ghost" data-testid="voyage-receipt-refresh" type="button" :disabled="loading" @click="load">
        刷新收样单
      </button>
    </div>

    <p v-if="sheet" class="rp-handover" data-testid="voyage-handover">{{ sheet.handover }}</p>

    <div v-if="sheet" class="rp-groups">
      <article
        v-for="g in sheet.groups"
        :key="g.group_key"
        class="rp-group"
        :data-status="g.group_status"
        :data-testid="`voy-receipt-group-${g.main_code}`"
      >
        <header class="rp-group-head">
          <strong>收样组 · 主样 {{ g.main_code }}</strong>
          <span class="rp-tag" :class="statusClass(g.group_status)">{{ g.group_status }}</span>
          <span class="rp-group-meta">{{ g.tube_count }} 管 · 计 {{ g.independent_units }} 个独立收样</span>
        </header>
        <ul class="rp-lines">
          <li v-for="t in g.tubes" :key="t.id" :data-testid="`voy-receipt-tube-${t.sample_code}`">
            <span class="rp-code">{{ t.sample_code }}</span>
            <span class="rp-role">{{ t.role }}</span>
            <span class="rp-tag" :class="tubeStatusClass(t.receipt_status)">{{ t.receipt_status }}</span>
            <span class="rp-dest">去向：{{ t.destination }}</span>
            <span class="rp-meta" v-if="t.receipt_no">单号 {{ t.receipt_no }}</span>
          </li>
        </ul>
      </article>
      <p v-if="!sheet.groups.length" class="rp-empty">该航次还没有沉积物样品管或收样记录。</p>
    </div>

    <div v-if="sheet && sheet.responsibilities.length" class="rp-resp-wrap" data-testid="voy-responsibility-list">
      <h4>结航移交的收样责任 —— 由责任人接着处理</h4>
      <article
        v-for="r in sheet.responsibilities"
        :key="r.id"
        class="rp-resp"
        :data-id="r.id"
        data-testid="voy-responsibility"
      >
        <div class="rp-resp-head">
          <strong>责任单 #{{ r.id }} · 组 {{ r.group_key }}</strong>
          <span class="rp-tag warn">{{ r.status }}</span>
          <span class="rp-owner" data-testid="voy-responsibility-owner">后续处理人：{{ r.owner }}</span>
        </div>
        <p class="rp-reason">{{ r.reason }}</p>
        <p class="rp-codes">涉及管：{{ r.tube_codes.join('、') }}</p>
        <div class="rp-resp-actions">
          <input
            v-model="continueNotes[r.id]"
            :data-testid="`voy-continue-note-${r.id}`"
            placeholder="处理说明（可选）"
          />
          <button
            class="btn primary"
            :data-testid="`voy-responsibility-continue-${r.id}`"
            type="button"
            :disabled="busy"
            @click="doContinue(r.id)"
          >
            责任人继续核对并补签收
          </button>
        </div>
      </article>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { listEntries } from '@/api/backend-service'
import { completeVoyageWithReceipt, continueResponsibility, loadReceiptSheet } from '@/api/receipt'
import type { EntryRow, ReceiptSheet, ReceiptSummary } from '@/data/types'

const props = defineProps<{ onCompleted?: () => void }>()

const voyages = ref<EntryRow[]>([])
const voyageRef = ref('')
const sheet = ref<ReceiptSheet | null>(null)
const loading = ref(false)
const busy = ref(false)
const banner = ref('')
const bannerOk = ref(true)
const operator = ref('航次负责人-王海')
const continueNotes = ref<Record<number, string>>({})

const summary = computed<ReceiptSummary>(
  () =>
    sheet.value?.summary ?? {
      tube_count: 0,
      signed_tube_count: 0,
      pending_tube_count: 0,
      conflict_tube_count: 0,
      group_count: 0,
      independent_receipt_count: 0,
      accepted_group_count: 0,
      accepted_independent_count: 0,
      conflict_group_count: 0,
      open_responsibility_count: 0,
    },
)

function setBanner(message: string, ok = true) {
  banner.value = message
  bannerOk.value = ok
}

async function loadVoyages() {
  try {
    const page = await listEntries('research_voyage', {})
    voyages.value = page.items
    if (!voyageRef.value) {
      const preferred = page.items.find((v) => String(v['航次编号']) === 'voy_v15') ?? page.items[0]
      if (preferred) voyageRef.value = String(preferred['航次编号'] ?? preferred.id)
    }
  } catch {
    voyages.value = []
  }
}

async function load() {
  if (!voyageRef.value) return
  loading.value = true
  try {
    sheet.value = await loadReceiptSheet(voyageRef.value)
  } catch (error) {
    setBanner(error instanceof Error ? error.message : '航次收样单读取失败', false)
    sheet.value = null
  } finally {
    loading.value = false
  }
}

async function doComplete() {
  if (!voyageRef.value) return
  busy.value = true
  try {
    const result = await completeVoyageWithReceipt(voyageRef.value, { operator: operator.value.trim() })
    setBanner(result.message || (result.ok ? '完成请求已处理' : '完成请求未通过'), Boolean(result.ok))
    await load()
    props.onCompleted?.()
  } catch (error) {
    setBanner(error instanceof Error ? error.message : '完成请求失败', false)
  } finally {
    busy.value = false
  }
}

async function doContinue(responsibilityId: number) {
  busy.value = true
  try {
    const result = await continueResponsibility(responsibilityId, {
      operator: operator.value.trim(),
      note: continueNotes.value[responsibilityId] || '',
    })
    setBanner(result.message || (result.ok ? '责任已继续处理' : '补签收失败'), Boolean(result.ok))
    await load()
  } catch (error) {
    setBanner(error instanceof Error ? error.message : '责任处理请求失败', false)
  } finally {
    busy.value = false
  }
}

function statusClass(status: string): string {
  if (status === '已交接') return 'ok'
  if (status === '分组冲突待澄清') return 'warn'
  if (status === '部分签收') return 'info'
  return 'muted'
}

function tubeStatusClass(status: string): string {
  if (status === '已签收') return 'ok'
  if (status === '分组冲突暂缓') return 'warn'
  return 'muted'
}

onMounted(async () => {
  await loadVoyages()
  await load()
})
</script>

<style scoped>
.voy-receipt-panel {
  background: linear-gradient(135deg, #f3efff 0%, #f8f6ff 100%);
  border: 1px solid #d4c7f0;
  border-radius: 10px;
  padding: 16px;
  margin-bottom: 16px;
}
.rp-head { display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; flex-wrap: wrap; }
.rp-title h3 { margin: 0 0 4px; font-size: 16px; color: #4a2f8a; }
.rp-title p { margin: 0; font-size: 12px; color: #5d6d7e; max-width: 660px; line-height: 1.6; }
.rp-voyage { display: flex; gap: 8px; align-items: flex-end; flex-wrap: wrap; }
.rp-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: #445; }
.rp-field input, .rp-field select {
  border: 1px solid #cfc4ea; border-radius: 6px; padding: 6px 8px; font-size: 13px; min-width: 200px; background: #fff;
}
.rp-banner { margin: 12px 0; padding: 8px 12px; border-radius: 6px; font-size: 13px; line-height: 1.6; }
.rp-banner.ok { background: #e8f8f0; color: #1e8449; border: 1px solid #abebc6; }
.rp-banner.err { background: #fde8e8; color: #c0392b; border: 1px solid #f5b7b1; }
.rp-chips { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 10px; margin: 12px 0; }
.chip { background: #fff; border: 1px solid #e0d8f5; border-left: 3px solid #7d5cc6; border-radius: 8px; padding: 10px 12px; display: flex; flex-direction: column; gap: 4px; }
.chip span { font-size: 12px; color: #667; }
.chip strong { font-size: 22px; color: #4a2f8a; }
.chip.good { border-left-color: #27ae60; }
.chip.good strong { color: #1e8449; }
.chip.warn { border-left-color: #e67e22; }
.chip.warn strong { color: #d35400; }
.rp-action-bar { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; margin: 10px 0; }
.rp-operator input { min-width: 180px; }
.rp-handover { font-size: 13px; color: #4a2f8a; background: #fff; border: 1px solid #e0d8f5; border-radius: 8px; padding: 10px 12px; line-height: 1.7; margin: 8px 0 12px; }
.rp-groups { display: flex; flex-direction: column; gap: 12px; }
.rp-group { background: #fff; border: 1px solid #e0d8f5; border-radius: 8px; padding: 12px; border-left: 4px solid #95a5a6; }
.rp-group[data-status='已交接'] { border-left-color: #27ae60; }
.rp-group[data-status='分组冲突待澄清'] { border-left-color: #e67e22; }
.rp-group[data-status='部分签收'] { border-left-color: #3498db; }
.rp-group-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 8px; }
.rp-group-head strong { color: #4a2f8a; font-size: 14px; }
.rp-group-meta { font-size: 12px; color: #7f8c8d; }
.rp-lines { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.rp-lines li { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; font-size: 13px; border-bottom: 1px dashed #eee; padding-bottom: 6px; }
.rp-code { font-weight: 600; color: #4a2f8a; min-width: 56px; }
.rp-role { color: #555; }
.rp-dest { color: #555; font-size: 12px; }
.rp-meta { color: #888; font-size: 12px; }
.rp-tag { display: inline-block; font-size: 11px; padding: 2px 8px; border-radius: 10px; background: #f0f2f5; color: #667; white-space: nowrap; }
.rp-tag.ok { background: #e8f8f0; color: #1e8449; }
.rp-tag.warn { background: #fef5e7; color: #d35400; }
.rp-tag.info { background: #e8f4fd; color: #2471a3; }
.rp-tag.muted { background: #f4f6f7; color: #7f8c8d; }
.rp-empty { color: #888; font-size: 13px; background: #fff; border-radius: 8px; padding: 16px; text-align: center; }
.rp-resp-wrap { margin-top: 16px; }
.rp-resp-wrap h4 { margin: 0 0 8px; font-size: 14px; color: #b9770e; }
.rp-resp { background: #fffdf5; border: 1px solid #f5d7a1; border-radius: 8px; padding: 12px; margin-bottom: 10px; }
.rp-resp-head { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.rp-owner { font-size: 12px; color: #b9770e; font-weight: 600; }
.rp-reason { margin: 8px 0 4px; font-size: 13px; color: #7e5109; line-height: 1.6; }
.rp-codes { margin: 0 0 8px; font-size: 12px; color: #9a7d4a; }
.rp-resp-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.rp-resp-actions input { flex: 1; min-width: 220px; border: 1px solid #e0c9a6; border-radius: 6px; padding: 6px 8px; font-size: 13px; }
</style>

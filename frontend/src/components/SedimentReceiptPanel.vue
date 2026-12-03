<template>
  <section class="receipt-panel" data-testid="sediment-receipt-panel">
    <header class="rp-head">
      <div class="rp-title">
        <h3>复样合批签收 · 航次收样单</h3>
        <p>同一航次的一份主样与它认可的一份复样组成一个收样组，独立收样数每组只计 1；收样单上两管去向分别可见。</p>
      </div>
      <div class="rp-voyage">
        <label class="rp-field">
          <span>航次编号</span>
          <input
            v-model="voyage"
            data-testid="receipt-voyage-input"
            placeholder="如 voy_v15"
            @keyup.enter="load"
          />
        </label>
        <button class="btn primary" data-testid="receipt-load" type="button" :disabled="loading" @click="load">
          {{ loading ? '核对中…' : '核对航次收样单' }}
        </button>
      </div>
    </header>

    <div v-if="banner" class="rp-banner" :class="bannerOk ? 'ok' : 'err'" data-testid="receipt-banner">
      {{ banner }}
    </div>

    <div v-if="sheet" class="rp-chips">
      <article class="chip" data-testid="chip-tubes"><span>实际到样管数</span><strong>{{ summary.tube_count }}</strong></article>
      <article class="chip good" data-testid="chip-signed"><span>已签收管</span><strong>{{ summary.signed_tube_count }}</strong></article>
      <article class="chip" data-testid="chip-groups"><span>独立收样组（主+复计1）</span><strong>{{ summary.independent_receipt_count }}</strong></article>
      <article class="chip good" data-testid="chip-accepted-groups"><span>已交接组</span><strong>{{ summary.accepted_group_count }}</strong></article>
      <article v-if="summary.conflict_group_count" class="chip warn" data-testid="chip-conflict"><span>分组冲突组</span><strong>{{ summary.conflict_group_count }}</strong></article>
      <article v-if="summary.open_responsibility_count" class="chip warn" data-testid="chip-responsibility"><span>待处理收样责任</span><strong>{{ summary.open_responsibility_count }}</strong></article>
    </div>

    <div v-if="sheet" class="rp-assign" data-testid="group-assignment">
      <h4>收样单申报分组核对（船方交样分组）</h4>
      <p class="rp-assign-hint">逐管确认每份复样对应的主样；主样与复样必须在同一航次。系统按此分组整批签收，并与台账当前归属核对冲突。</p>
      <div class="rp-assign-grid">
        <label v-for="t in replicateTubes" :key="t.id" class="rp-assign-row" :data-testid="`assignment-row-${t.sample_code}`">
          <span class="rp-code">{{ t.sample_code }}</span>
          <span class="rp-role">复样</span>
          <span class="rp-arrow">归入主样</span>
          <select v-model="declaredMain[t.id]" :data-testid="`assignment-main-${t.sample_code}`">
            <option value="" disabled>选择主样</option>
            <option v-for="m in mainTubes" :key="m.id" :value="m.sample_code">{{ m.sample_code }}（{{ m.station || '同航次' }}）</option>
          </select>
          <span class="rp-current" :class="{ mismatch: declaredMain[t.id] && declaredMain[t.id] !== t.current_parent_code }">
            台账现挂：{{ t.current_parent_code || '—' }}
            <template v-if="declaredMain[t.id] && declaredMain[t.id] !== t.current_parent_code">（分组冲突，签收时暂缓并留责任）</template>
          </span>
        </label>
        <p v-if="!replicateTubes.length" class="rp-empty">本航次暂未登记复样管。</p>
      </div>
    </div>

    <div class="rp-action-bar">
      <label class="rp-field rp-operator">
        <span>签收操作人</span>
        <input v-model="operator" data-testid="receipt-operator" placeholder="岸上收样员" />
      </label>
      <button class="btn primary" data-testid="batch-receipt" type="button" :disabled="busy || !voyage.trim()" @click="doBatch">
        复样合批签收（按申报分组）
      </button>
      <button class="btn" data-testid="split-toggle" type="button" @click="showSplit = !showSplit">
        {{ showSplit ? '收起拆分表单' : '实验员拆分错挂复样' }}
      </button>
      <button class="btn ghost" data-testid="receipt-refresh" type="button" :disabled="loading" @click="load">刷新收样单</button>
    </div>

    <form v-if="showSplit" class="rp-split-form" data-testid="split-form" @submit.prevent="doSplit">
      <label class="rp-field">
        <span>待拆复样管</span>
        <select v-model="splitSample" data-testid="split-sample">
          <option value="" disabled>选择复样管</option>
          <option v-for="t in replicateTubes" :key="t.id" :value="t.sample_code">
            {{ t.sample_code }}（现挂主样：{{ t.current_parent_code || '未登记' }}）
          </option>
        </select>
      </label>
      <label class="rp-field">
        <span>拆回主样（须同航次）</span>
        <select v-model="splitTarget" data-testid="split-target">
          <option value="" disabled>选择目标主样</option>
          <option v-for="m in mainTubes" :key="m.id" :value="m.sample_code">{{ m.sample_code }}</option>
        </select>
      </label>
      <label class="rp-field">
        <span>拆分实验员</span>
        <input v-model="splitOperator" data-testid="split-operator" placeholder="岸上实验员姓名/角色" />
      </label>
      <label class="rp-field rp-grow">
        <span>拆分说明</span>
        <input v-model="splitRemark" data-testid="split-remark" placeholder="如：R 错挂 S21，拆回 S22" />
      </label>
      <button class="btn primary" data-testid="split-submit" type="submit" :disabled="busy">执行拆分</button>
    </form>

    <div v-if="sheet" class="rp-groups">
      <article
        v-for="g in sheet.groups"
        :key="g.group_key"
        class="rp-group"
        :data-status="g.group_status"
        :data-testid="`receipt-group-${g.main_code}`"
      >
        <header class="rp-group-head">
          <strong>收样组 · 主样 {{ g.main_code }}</strong>
          <span class="rp-tag" :class="statusClass(g.group_status)" data-testid="group-status">{{ g.group_status }}</span>
          <span class="rp-group-meta">{{ g.tube_count }} 管 · 独立收样计 {{ g.independent_units }} 个 · 签收 {{ g.signed_tube_count }}/{{ g.tube_count }}</span>
        </header>
        <div class="table-scroll">
          <table class="data-table rp-tube-table">
            <thead>
              <tr>
                <th>管号</th><th>角色</th><th>当前归属主样</th><th>签收状态</th>
                <th>签收单号</th><th>两管去向</th><th>经办人 / 时间</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="t in g.tubes" :key="t.id" :data-testid="`receipt-tube-${t.sample_code}`">
                <td class="rp-code">{{ t.sample_code }}</td>
                <td>{{ t.role }}</td>
                <td>{{ t.current_parent_code || '—' }}</td>
                <td><span class="rp-tag" :class="tubeStatusClass(t.receipt_status)">{{ t.receipt_status }}</span></td>
                <td>{{ t.receipt_no || '—' }}</td>
                <td class="rp-dest">{{ t.destination }}</td>
                <td class="rp-meta">
                  {{ t.sign_operator || t.split_operator || '—' }}
                  <template v-if="t.signed_at"> · {{ t.signed_at }}</template>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-if="g.conflict?.message" class="rp-conflict" data-testid="group-conflict">⚠ {{ g.conflict.message }}</p>
      </article>
      <p v-if="!sheet.groups.length" class="rp-empty" data-testid="receipt-empty">
        该航次暂无沉积物样品管。可在上方「登记沉积物样品」时填写样品编号、航次编号、样品角色（主样/复样）与主样编号。
      </p>
    </div>

    <div v-if="sheet && sheet.responsibilities.length" class="rp-resp-wrap" data-testid="responsibility-list">
      <h4>拆分未清楚的收样责任（结航后可继续处理）</h4>
      <article
        v-for="r in sheet.responsibilities"
        :key="r.id"
        class="rp-resp"
        :data-id="r.id"
        data-testid="receipt-responsibility"
      >
        <div class="rp-resp-head">
          <strong>责任单 #{{ r.id }} · 组 {{ r.group_key }}</strong>
          <span class="rp-tag warn">{{ r.status }}</span>
          <span class="rp-owner" data-testid="responsibility-owner">收样责任人：{{ r.owner }}</span>
        </div>
        <p class="rp-reason">{{ r.reason }}</p>
        <p class="rp-codes">涉及管：{{ r.tube_codes.join('、') }} ｜ 登记于 {{ r.created_at }}</p>
        <div class="rp-resp-actions">
          <input
            v-model="continueNotes[r.id]"
            :data-testid="`continue-note-${r.id}`"
            placeholder="继续处理说明（可选）"
          />
          <button
            class="btn primary"
            :data-testid="`responsibility-continue-${r.id}`"
            type="button"
            :disabled="busy"
            @click="doContinue(r.id)"
          >
            拆分已清，继续核对并补签收
          </button>
        </div>
      </article>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  continueResponsibility,
  loadReceiptSheet,
  splitReplicate,
  submitBatchReceipt,
} from '@/api/receipt'
import type { ReceiptSheet, ReceiptSummary } from '@/data/types'

const props = defineProps<{ onChanged?: () => void }>()

const voyage = ref('voy_v15')
const sheet = ref<ReceiptSheet | null>(null)
const loading = ref(false)
const busy = ref(false)
const banner = ref('')
const bannerOk = ref(true)

const operator = ref('岸上收样员-周签收')
const showSplit = ref(false)
const splitSample = ref('')
const splitTarget = ref('')
const splitOperator = ref('岸上实验员-林拆')
const splitRemark = ref('')
const continueNotes = ref<Record<number, string>>({})
// 收样单申报分组：复样管 id -> 申报主样编号，默认取台账当前归属。
const declaredMain = ref<Record<number, string>>({})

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

const mainTubes = computed(() => (sheet.value?.tubes ?? []).filter((t) => t.role === '主样'))
const replicateTubes = computed(() => (sheet.value?.tubes ?? []).filter((t) => t.role === '复样'))

function setBanner(message: string, ok = true) {
  banner.value = message
  bannerOk.value = ok
}

async function load() {
  const target = voyage.value.trim()
  if (!target) {
    setBanner('请先填写航次编号', false)
    return
  }
  loading.value = true
  try {
    sheet.value = await loadReceiptSheet(target)
    // 申报分组默认跟随台账当前归属；拆分落账后刷新会反映新归属。
    declaredMain.value = {}
    for (const tube of sheet.value.tubes) {
      if (tube.role === '复样') {
        declaredMain.value[tube.id] = tube.current_parent_code || tube.main_code || ''
      }
    }
    if (banner.value && bannerOk.value) banner.value = ''
  } catch (error) {
    setBanner(error instanceof Error ? error.message : '航次收样单读取失败', false)
    sheet.value = null
  } finally {
    loading.value = false
  }
}

function buildDeclaredGroups() {
  const missing = replicateTubes.value.filter((t) => !declaredMain.value[t.id])
  if (missing.length) {
    throw new Error(`请为复样管 ${missing.map((t) => t.sample_code).join('、')} 确认归入的主样`)
  }
  return mainTubes.value.map((main) => ({
    main: main.sample_code,
    replicates: replicateTubes.value
      .filter((rep) => declaredMain.value[rep.id] === main.sample_code)
      .map((rep) => rep.sample_code),
  }))
}

async function doBatch() {
  const target = voyage.value.trim()
  if (!target) return
  let groups: Array<{ main: string; replicates: string[] }>
  try {
    groups = buildDeclaredGroups()
  } catch (error) {
    setBanner(error instanceof Error ? error.message : '分组核对未完成', false)
    return
  }
  busy.value = true
  try {
    const result = await submitBatchReceipt({
      voyage: target,
      operator: operator.value.trim(),
      groups,
    })
    setBanner(result.message || (result.ok ? '合批签收完成' : '合批签收未完成'), Boolean(result.ok))
    await load()
    props.onChanged?.()
  } catch (error) {
    setBanner(error instanceof Error ? error.message : '合批签收请求失败', false)
  } finally {
    busy.value = false
  }
}

async function doSplit() {
  if (!splitSample.value || !splitTarget.value) {
    setBanner('请选择待拆复样管和拆回的目标主样', false)
    return
  }
  busy.value = true
  try {
    const result = await splitReplicate({
      voyage: voyage.value.trim(),
      sample: splitSample.value,
      to_main: splitTarget.value,
      operator: splitOperator.value.trim() || '岸上实验员',
      remark: splitRemark.value.trim(),
    })
    setBanner(result.message || (result.ok ? '拆分完成' : '拆分失败'), Boolean(result.ok))
    if (result.ok) {
      splitSample.value = ''
      splitTarget.value = ''
      splitRemark.value = ''
    }
    await load()
    props.onChanged?.()
  } catch (error) {
    setBanner(error instanceof Error ? error.message : '拆分请求失败', false)
  } finally {
    busy.value = false
  }
}

async function doContinue(responsibilityId: number) {
  busy.value = true
  try {
    const result = await continueResponsibility(responsibilityId, {
      operator: splitOperator.value.trim() || operator.value.trim(),
      note: continueNotes.value[responsibilityId] || '',
    })
    setBanner(result.message || (result.ok ? '责任已继续处理' : '补签收失败'), Boolean(result.ok))
    await load()
    props.onChanged?.()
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

onMounted(load)
</script>

<style scoped>
.receipt-panel {
  background: linear-gradient(135deg, #eef6ff 0%, #f7fbff 100%);
  border: 1px solid #bdd7ee;
  border-radius: 10px;
  padding: 16px;
  margin-bottom: 16px;
}
.rp-head { display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; flex-wrap: wrap; }
.rp-title h3 { margin: 0 0 4px; font-size: 16px; color: #1a5276; }
.rp-title p { margin: 0; font-size: 12px; color: #5d6d7e; max-width: 640px; line-height: 1.6; }
.rp-voyage { display: flex; gap: 8px; align-items: flex-end; flex-wrap: wrap; }
.rp-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: #445; }
.rp-field input, .rp-field select {
  border: 1px solid #c5d5e4; border-radius: 6px; padding: 6px 8px; font-size: 13px; min-width: 150px; background: #fff;
}
.rp-banner { margin: 12px 0; padding: 8px 12px; border-radius: 6px; font-size: 13px; line-height: 1.5; }
.rp-banner.ok { background: #e8f8f0; color: #1e8449; border: 1px solid #abebc6; }
.rp-banner.err { background: #fde8e8; color: #c0392b; border: 1px solid #f5b7b1; }
.rp-chips { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 10px; margin: 12px 0; }
.chip { background: #fff; border: 1px solid #d6e4f0; border-left: 3px solid #3498db; border-radius: 8px; padding: 10px 12px; display: flex; flex-direction: column; gap: 4px; }
.chip span { font-size: 12px; color: #667; }
.chip strong { font-size: 22px; color: #1a5276; }
.chip.good { border-left-color: #27ae60; }
.chip.good strong { color: #1e8449; }
.chip.warn { border-left-color: #e67e22; }
.chip.warn strong { color: #d35400; }
.rp-action-bar { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; margin: 10px 0; }
.rp-operator input { min-width: 180px; }
.rp-split-form {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 10px; align-items: end;
  background: #fff; border: 1px dashed #e67e22; border-radius: 8px; padding: 12px; margin: 10px 0;
}
.rp-grow { grid-column: span 2; min-width: 220px; }
.rp-groups { display: flex; flex-direction: column; gap: 12px; margin-top: 12px; }
.rp-group { background: #fff; border: 1px solid #d6e4f0; border-radius: 8px; padding: 12px; border-left: 4px solid #95a5a6; }
.rp-group[data-status='已交接'] { border-left-color: #27ae60; }
.rp-group[data-status='分组冲突待澄清'] { border-left-color: #e67e22; }
.rp-group[data-status='部分签收'] { border-left-color: #3498db; }
.rp-group-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 8px; }
.rp-group-head strong { color: #1a5276; font-size: 14px; }
.rp-group-meta { font-size: 12px; color: #7f8c8d; }
.rp-tag { display: inline-block; font-size: 11px; padding: 2px 8px; border-radius: 10px; background: #f0f2f5; color: #667; white-space: nowrap; }
.rp-tag.ok { background: #e8f8f0; color: #1e8449; }
.rp-tag.warn { background: #fef5e7; color: #d35400; }
.rp-tag.info { background: #e8f4fd; color: #2471a3; }
.rp-tag.muted { background: #f4f6f7; color: #7f8c8d; }
.rp-tube-table { margin: 0; }
.rp-code { font-weight: 600; color: #1a5276; white-space: nowrap; }
.rp-dest { font-size: 12px; color: #555; }
.rp-meta { font-size: 12px; color: #777; white-space: nowrap; }
.rp-conflict { margin: 8px 0 0; font-size: 12px; color: #b9770e; background: #fef9e7; border-radius: 6px; padding: 6px 10px; }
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
.rp-assign { background: #fff; border: 1px solid #d6e4f0; border-radius: 8px; padding: 12px; margin: 12px 0 4px; }
.rp-assign h4 { margin: 0 0 4px; font-size: 14px; color: #1a5276; }
.rp-assign-hint { margin: 0 0 10px; font-size: 12px; color: #667; line-height: 1.6; }
.rp-assign-grid { display: flex; flex-direction: column; gap: 8px; }
.rp-assign-row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; font-size: 13px; }
.rp-assign-row .rp-code { min-width: 56px; }
.rp-assign-row .rp-role { color: #555; }
.rp-arrow { color: #999; font-size: 12px; }
.rp-assign-row select { border: 1px solid #c5d5e4; border-radius: 6px; padding: 5px 8px; font-size: 13px; min-width: 160px; background: #fff; }
.rp-current { font-size: 12px; color: #7f8c8d; }
.rp-current.mismatch { color: #d35400; font-weight: 600; }
</style>

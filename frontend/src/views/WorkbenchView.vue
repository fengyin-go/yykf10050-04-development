<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in columns" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in columns" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="needsConfirmation(action) ? openConfirm(action, row) : runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="columns.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="confirmingRow" class="modal-backdrop" data-testid="confirm-modal">
      <div class="modal">
        <h3>{{ confirmValues.action }} · {{ confirmingRow[meta.fields[0]] }}</h3>
        <dl v-if="trace" class="confirm-trace" data-testid="review-trace">
          <div v-for="item in traceDisplay" :key="item.label" class="trace-item">
            <dt>{{ item.label }}</dt>
            <dd>{{ item.value ?? '—' }}</dd>
          </div>
        </dl>
        <label v-for="field in confirmFields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="confirmValues[field]" :data-testid="`confirm-${field}`" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="confirmingRow = null">取消</button>
          <button class="btn primary" data-testid="submit-confirm" type="button" @click="submitConfirm">
            确认提交
          </button>
        </div>
      </div>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="noticeMessage" class="notice-text" data-testid="notice">{{ noticeMessage }}</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  displayFields,
  downloadEntries,
  getEntry,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const columns = displayFields(meta.key)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const noticeMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const confirmingRow = ref<EntryRow | null>(null)
const confirmValues = ref<Record<string, string>>({})
const trace = ref<Record<string, unknown> | null>(null)
const confirmFields = computed(() => {
  if (meta.key === 'review') return ['人工等级', '人工意见']
  if (meta.key === 'risk_result') return ['人工等级', '人工意见']
  return []
})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    noticeMessage.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

function needsConfirmation(action: string) {
  return action === '复核确认' || (meta.key === 'risk_result' && action === '评估确认')
}

const traceDisplay = computed(() => {
  const data = trace.value
  if (!data) return []
  return [
    { label: '来源评估', value: data['来源评估'] },
    { label: '来源条款', value: data['来源条款'] },
    { label: '原始等级', value: data['原始等级'] },
    { label: '模型置信度', value: data['模型置信度'] },
    { label: '命中分类', value: data['命中分类'] },
    { label: '人工等级', value: data['人工等级'] },
    { label: '生效的人工意见', value: data['生效的人工意见'] },
    { label: '状态', value: data['状态'] },
  ]
})

function openConfirm(action: string, row: EntryRow) {
  confirmingRow.value = row
  confirmValues.value = {
    action,
    '人工等级': String(row['原评估结果'] ?? row['风险等级'] ?? ''),
    '人工意见': '',
  }
  trace.value = null
  errorMessage.value = ''
  void loadTrace(row)
}

async function loadTrace(row: EntryRow) {
  if (meta.key !== 'review' && meta.key !== 'risk_result') return
  try {
    const detail = await getEntry(meta.key, Number(row.id))
    trace.value = (detail['复核链路'] as unknown as Record<string, unknown> | undefined) ?? null
  } catch {
    trace.value = null
  }
}

async function submitConfirm() {
  if (!confirmingRow.value) return
  const action = confirmValues.value.action
  const values = { ...confirmValues.value }
  delete values.action
  await runAction(action, confirmingRow.value, values)
  if (errorMessage.value) return
  confirmingRow.value = null
}

async function runAction(action: string, row: EntryRow, values: Record<string, string> = {}) {
  errorMessage.value = ''
  noticeMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action, values)
    if (!result.ok) throw new Error(result.message)
    noticeMessage.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>

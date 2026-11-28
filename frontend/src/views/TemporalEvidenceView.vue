<template>
  <section class="page" data-module="temporal-evidence">
    <header class="page-head">
      <div>
        <h2>时刻取证与标定凭据核验</h2>
        <p class="page-desc">
          存量试验日期按日期精度迁移（不虚构时刻）；补报带时区时刻只确认一次；
          标定凭据按明确生效窗口核定设备使用资格，待确认更正不顶替旧证。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" type="button" @click="runMigration">执行存量迁移</button>
        <button class="btn" type="button" @click="refresh">刷新台账</button>
      </div>
    </header>

    <p v-if="message" class="page-desc" :class="{ 'error-text': !lastOk }">{{ message }}</p>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">已确认凭据</span>
        <strong class="stat-value">{{ confirmedCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待确认更正</span>
        <strong class="stat-value">{{ pendingCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已受理复核</span>
        <strong class="stat-value">{{ acceptedReviews }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待补证复核</span>
        <strong class="stat-value">{{ pendingReviews }}</strong>
      </article>
    </div>

    <div class="filter-bar">
      <label class="filter-item">
        <span>仪器编号</span>
        <input v-model="credForm.仪器编号" placeholder="如 EQUI-SZ-001" />
      </label>
      <label class="filter-item">
        <span>生效开始（本地墙钟）</span>
        <input v-model="credForm.生效开始" placeholder="2026-09-15 09:00" />
      </label>
      <label class="filter-item">
        <span>生效结束（本地墙钟）</span>
        <input v-model="credForm.生效结束" placeholder="2026-09-15 17:00" />
      </label>
      <label class="filter-item">
        <span>准用范围（更正时填写）</span>
        <input v-model="credForm.准用范围" placeholder="留空默认全项目准用" />
      </label>
      <button class="btn primary" type="button" @click="registerCredential">登记并确认凭据</button>
      <button class="btn" type="button" @click="amendCredential">发待确认更正</button>
    </div>

    <div class="filter-bar">
      <label class="filter-item">
        <span>补报试验编号</span>
        <input v-model="importForm.试验编号" placeholder="如 SY-A1-04" />
      </label>
      <label class="filter-item">
        <span>试验时刻（带时区）</span>
        <input v-model="importForm.试验时刻" placeholder="2026-09-15T14:30:00+08:00" />
      </label>
      <label class="filter-item">
        <span>补报导入号</span>
        <input v-model="importForm.补报导入号" placeholder="IMP-xxxx" />
      </label>
      <button class="btn primary" type="button" @click="importSupplement">补报导入（幂等）</button>
    </div>

    <div class="filter-bar">
      <label class="filter-item">
        <span>报告id</span>
        <input v-model.number="reviewForm.报告id" placeholder="如 1" />
      </label>
      <label class="filter-item">
        <span>试验记录id</span>
        <input v-model.number="reviewForm.试验记录id" placeholder="补报后返回的 id" />
      </label>
      <label class="filter-item">
        <span>仪器编号</span>
        <input v-model="reviewForm.仪器编号" placeholder="EQUI-SZ-001" />
      </label>
      <button class="btn primary" type="button" @click="submitReview">提交报告复核</button>
      <button class="btn ghost" type="button" @click="traceReport">回查历史报告关联</button>
    </div>

    <h3>标定凭据版本</h3>
    <table class="data-table">
      <thead>
        <tr>
          <th>凭据编号</th><th>仪器编号</th><th>版本</th><th>状态</th>
          <th>准用范围</th><th>生效开始(UTC)</th><th>生效结束(UTC)</th><th>更正说明</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in credentials" :key="String(row.id)" :data-status="String(row.凭据状态)">
          <td>{{ row.凭据编号 }}</td>
          <td>{{ row.仪器编号 }}</td>
          <td>V{{ row.版本号 }}</td>
          <td>{{ row.凭据状态 === 'confirmed' ? '已确认' : '待确认' }}</td>
          <td>{{ row.准用范围 }}</td>
          <td>{{ row.生效开始_utc }}</td>
          <td>{{ row.生效结束_utc }}</td>
          <td>{{ row.更正说明 || '—' }}</td>
        </tr>
        <tr v-if="!credentials.length">
          <td colspan="8" class="empty-state">尚未登记时刻取证凭据</td>
        </tr>
      </tbody>
    </table>

    <h3>报告复核台账</h3>
    <table class="data-table">
      <thead>
        <tr>
          <th>复核id</th><th>报告</th><th>试验编号</th><th>发生精度</th>
          <th>复核状态</th><th>认可凭据</th><th>认可设备版本</th><th>核验说明</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in reviews" :key="String(row.id)" :data-status="String(row.复核状态)">
          <td>{{ row.id }}</td>
          <td>{{ row.报告编号 }}</td>
          <td>{{ row.试验编号 }}</td>
          <td>{{ row.发生精度 === 'instant' ? '明确时刻' : '日期精度' }}</td>
          <td>{{ row.复核状态 }}</td>
          <td>{{ row.认可凭据编号 || '—' }}</td>
          <td>{{ row.认可设备版本 ? `V${row.认可设备版本}` : '—' }}</td>
          <td>{{ row.核验说明 }}</td>
        </tr>
        <tr v-if="!reviews.length">
          <td colspan="8" class="empty-state">尚无复核记录</td>
        </tr>
      </tbody>
    </table>

    <footer class="page-foot">
      <span>时刻取证工作流：迁移 → 凭据登记 → 更正（可选）→ 补报 → 复核回写</span>
      <span v-if="traceLinks">历史关联回查：{{ traceLinks }} 条</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { request } from '@/api/client'

type CredentialRow = {
  id: number
  凭据编号: string
  仪器编号: string
  版本号: number
  凭据状态: 'confirmed' | 'pending'
  准用范围: string
  生效开始_utc: string
  生效结束_utc: string
  更正说明: string
}

type ReviewRow = {
  id: number
  报告编号: string
  试验编号: string
  发生精度: string
  复核状态: string
  认可凭据编号: string | null
  认可设备版本: number | null
  核验说明: string
}

async function postJson(path: string, body: unknown): Promise<any> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  return await response.json()
}

const credentials = ref<CredentialRow[]>([])
const reviews = ref<ReviewRow[]>([])
const message = ref('')
const lastOk = ref(true)
const traceLinks = ref(0)

const credForm = ref({ 仪器编号: 'EQUI-SZ-001', 生效开始: '2026-09-15 09:00', 生效结束: '2026-09-15 17:00', 准用范围: '' })
const importForm = ref({ 试验编号: '', 试验时刻: '', 补报导入号: '' })
const reviewForm = ref<{ 报告id: number | ''; 试验记录id: number | ''; 仪器编号: string }>({
  报告id: 1,
  试验记录id: '',
  仪器编号: 'EQUI-SZ-001',
})

const confirmedCount = computed(() => credentials.value.filter((row) => row.凭据状态 === 'confirmed').length)
const pendingCount = computed(() => credentials.value.filter((row) => row.凭据状态 === 'pending').length)
const acceptedReviews = computed(() => reviews.value.filter((row) => row.复核状态 === '已受理').length)
const pendingReviews = computed(() => reviews.value.filter((row) => row.复核状态 === '待补证').length)

function notify(ok: boolean, text: string) {
  lastOk.value = ok
  message.value = text
}

async function refresh() {
  const [credRes, reviewRes] = await Promise.all([
    request('/api/temporal/calibration/credentials'),
    request('/api/temporal/reviews'),
  ])
  const credJson = await credRes.json()
  const reviewJson = await reviewRes.json()
  credentials.value = credJson.items
  reviews.value = reviewJson.items
}

async function runMigration() {
  const data = await postJson('/api/temporal/lab-test/migrate', {})
  notify(data.ok, `${data.message}（新迁移 ${data.migrated} 条，跳过 ${data.skipped} 条）`)
  await refresh()
}

async function registerCredential() {
  const data = await postJson('/api/temporal/calibration/credentials', { values: { ...credForm.value } })
  notify(data.ok, data.message)
  await refresh()
}

async function amendCredential() {
  const data = await postJson('/api/temporal/calibration/credentials/amend', { values: { ...credForm.value } })
  notify(data.ok, data.message)
  await refresh()
}

async function importSupplement() {
  const data = await postJson('/api/temporal/lab-test/supplementary-import', { values: { ...importForm.value } })
  notify(data.ok, data.message)
  if (data.entry) reviewForm.value.试验记录id = data.entry.id
  await refresh()
}

async function submitReview() {
  const data = await postJson('/api/temporal/reviews', { ...reviewForm.value })
  notify(data.ok, data.message)
  await refresh()
}

async function traceReport() {
  const response = await request(`/api/temporal/reports/${reviewForm.value.报告id}/trace`)
  const data = await response.json()
  traceLinks.value = data.links?.length ?? 0
  notify(true, `历史报告关联回查完成：${traceLinks.value} 条原标定记录（仅供回查，不可无证替换）`)
}

onMounted(refresh)
</script>

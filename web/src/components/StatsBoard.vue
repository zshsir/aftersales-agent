<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, type StatsOverview } from '../api'

const props = defineProps<{ userId: number }>()
const data = ref<StatsOverview | null>(null)
const error = ref('')
const loading = ref(false)

const INTENT_TEXT: Record<string, string> = {
  order_query: '订单查询', return_refund: '退货退款', exchange: '换货',
  repair: '维修', policy_qa: '政策咨询', complaint: '投诉', other: '其他',
}
const STATUS_TEXT: Record<string, string> = {
  open: '进行中', pending_approval: '待审批', resolved: '已解决', rejected: '已驳回',
}
const STATUS_COLOR: Record<string, string> = {
  open: '#94a3b8', pending_approval: '#e8a33d', resolved: '#0f766e', rejected: '#be123c',
}
const RISK_TEXT: Record<string, string> = { low: '低风险', mid: '中风险', high: '高风险' }
const RISK_COLOR: Record<string, string> = { low: '#0f766e', mid: '#e8a33d', high: '#be123c' }

const intentRows = computed(() => {
  const src = data.value?.by_intent ?? {}
  const max = Math.max(1, ...Object.values(src))
  return Object.entries(src).map(([k, v]) => ({
    key: k, label: INTENT_TEXT[k] || k, value: v, pct: (v / max) * 100,
  }))
})

const statusRows = computed(() => {
  const src = data.value?.by_status ?? {}
  const total = data.value?.total || 1
  return Object.entries(src).map(([k, v]) => ({
    key: k, label: STATUS_TEXT[k] || k, value: v, pct: (v / total) * 100, color: STATUS_COLOR[k] || '#94a3b8',
  }))
})

const trendMax = computed(() => Math.max(1, ...(data.value?.trend ?? []).map((t) => t.count)))

function fmtMinutes(m: number | null) {
  if (m === null) return '—'
  return m >= 60 ? `${(m / 60).toFixed(1)} 小时` : `${m} 分钟`
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await api.stats(props.userId)
  } catch (e: any) {
    error.value = String(e?.message || e).includes('403') ? '当前身份无权查看运营数据' : '加载失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)
defineExpose({ load })
</script>

<template>
  <div class="eval">
    <div v-if="error" class="card" style="padding: 16px; color: var(--ink3); font-size: 12.5px">
      {{ error }}
    </div>

    <template v-else-if="data && !data.empty">
      <div class="metric-grid" style="margin-bottom: 14px">
        <div class="metric">
          <div class="label">工单总量</div>
          <div class="value">{{ data.total }}</div>
          <div class="foot">近 7 天分布见下方趋势</div>
        </div>
        <div class="metric">
          <div class="label">转人工率</div>
          <div class="value">{{ (data.escalation_rate * 100).toFixed(1) }}%</div>
          <div class="foot">{{ data.escalated }} 条需审批 · 自动放行 {{ (data.auto_rate * 100).toFixed(1) }}%</div>
        </div>
        <div class="metric">
          <div class="label">平均处理时长</div>
          <div class="value" style="font-size: 22px">{{ fmtMinutes(data.avg_handle_minutes) }}</div>
          <div class="foot">已结案工单口径</div>
        </div>
        <div class="metric">
          <div class="label">待审批积压</div>
          <div class="value" :style="{ color: data.pending_count ? 'var(--amber)' : 'var(--teal)' }">
            {{ data.pending_count }}
          </div>
          <div class="foot">
            {{ data.pending_count ? `最久已等待 ${data.oldest_pending_hours} 小时` : '无积压' }}
          </div>
        </div>
      </div>

      <div class="grid g-2" style="margin-bottom: 14px">
        <div class="card">
          <div class="card-head">
            <h2>意图分布</h2>
            <span class="hint">识别结果，反映客户诉求结构</span>
          </div>
          <div style="padding: 0 16px 14px">
            <div v-for="r in intentRows" :key="r.key" class="bar-row">
              <span class="nm">{{ r.label }}</span>
              <div class="track">
                <i :style="{ width: r.pct + '%', background: '#1a56db' }"></i>
              </div>
              <span class="pct">{{ r.value }}</span>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-head">
            <h2>状态与风险</h2>
            <span class="hint">结案结构</span>
          </div>
          <div style="padding: 0 16px 14px">
            <div v-for="r in statusRows" :key="r.key" class="bar-row">
              <span class="nm">{{ r.label }}</span>
              <div class="track">
                <i :style="{ width: r.pct + '%', background: r.color }"></i>
              </div>
              <span class="pct">{{ r.value }}</span>
            </div>
            <div style="display: flex; gap: 14px; margin-top: 10px; font-size: 11.5px; color: var(--ink3)">
              <span v-for="(v, k) in data.by_risk" :key="k">
                <i :style="{ display: 'inline-block', width: '8px', height: '8px', borderRadius: '2px', background: RISK_COLOR[k], marginRight: '5px' }"></i>
                {{ RISK_TEXT[k] || k }} {{ v }}
              </span>
            </div>
          </div>
        </div>
      </div>

      <div class="grid g-2" style="margin-bottom: 14px">
        <div class="card">
          <div class="card-head">
            <h2>近 7 天工单量</h2>
            <span class="hint">按创建时间聚合</span>
          </div>
          <div style="display: flex; align-items: flex-end; gap: 10px; height: 140px; padding: 0 18px 16px">
            <div
              v-for="t in data.trend"
              :key="t.day"
              style="flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: flex-end; height: 100%"
            >
              <div style="font-size: 11px; color: var(--ink2); font-weight: 600; margin-bottom: 4px">{{ t.count }}</div>
              <div
                :style="{
                  width: '100%',
                  maxWidth: '46px',
                  height: Math.max(4, (t.count / trendMax) * 96) + 'px',
                  background: 'linear-gradient(180deg, #3b82f6, #1a56db)',
                  borderRadius: '4px 4px 0 0',
                }"
              ></div>
              <div style="font-size: 10.5px; color: var(--ink3); margin-top: 6px">{{ t.day }}</div>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-head">
            <h2>积压最久 5 条</h2>
            <span class="hint">待审批 · 按等待时长排序</span>
          </div>
          <div style="padding: 0 16px 12px">
            <div v-if="!data.backlog.length" style="font-size: 12px; color: var(--ink3); padding: 8px 0">
              当前没有待审批工单。
            </div>
            <div v-for="b in data.backlog" :key="b.id" class="backlog-row">
              <span class="no">{{ b.ticket_no }}</span>
              <span class="tag" :style="{ color: RISK_COLOR[b.risk] || 'var(--ink3)', borderColor: RISK_COLOR[b.risk] || 'var(--line)' }">
                {{ RISK_TEXT[b.risk] || b.risk }}
              </span>
              <span class="rsn">{{ b.reason }}</span>
              <span class="hrs" :style="{ color: b.hours > 48 ? 'var(--red)' : 'var(--ink2)' }">
                {{ b.hours >= 24 ? (b.hours / 24).toFixed(1) + ' 天' : b.hours + ' 小时' }}
              </span>
            </div>
          </div>
        </div>
      </div>

      <div style="font-size: 11px; color: var(--ink3); margin-top: 4px; line-height: 1.7">
        口径说明：转人工率 = 需人工审批的工单 / 工单总量；平均处理时长只统计已结案工单
        （创建到最终答复）。数据按租户隔离，客户身份无权查看本页。
      </div>
    </template>

    <div v-else-if="loading" class="card" style="padding: 20px; color: var(--ink3); font-size: 12.5px">加载中…</div>
    <div v-else class="card" style="padding: 20px; color: var(--ink3); font-size: 12.5px">暂无数据</div>
  </div>
</template>

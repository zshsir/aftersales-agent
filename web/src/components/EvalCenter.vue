<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api, type EvalBlock, type EvalReport } from '../api'

const report = ref<EvalReport | null>(null)
const loading = ref(false)
const error = ref('')

const INTENT_TEXT: Record<string, string> = {
  order_query: '订单查询', return_refund: '退货退款', exchange: '换货',
  repair: '维修', policy_qa: '政策咨询', complaint: '投诉', other: '其他',
}

function pct(v: number | null) {
  return v === null ? '—' : (v * 100).toFixed(1) + '%'
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    report.value = await api.evalReport()
  } catch {
    error.value = '尚未生成评估报告，点击右上角运行一次'
  } finally {
    loading.value = false
  }
}

async function run() {
  loading.value = true
  error.value = ''
  try {
    report.value = await api.runEval()
  } catch (e: any) {
    error.value = '评估执行失败'
  } finally {
    loading.value = false
  }
}

function blocks(): { name: string; hint: string; b: EvalBlock | undefined }[] {
  return [
    { name: '主集', hint: '按业务规则标注的功能用例', b: report.value?.main },
    { name: '对抗集', hint: '规则冻结后编写，测失效边界', b: report.value?.adversarial },
  ]
}

onMounted(load)
</script>

<template>
  <div class="eval">
    <div style="display:flex;align-items:center;gap:10px;margin-bottom:14px">
      <div style="font-size:12px;color:var(--ink3)">
        <template v-if="report">
          生成于 {{ report.generated_at.replace('T', ' ') }} · 模型 {{ report.model }}
        </template>
        <template v-else>尚未运行</template>
      </div>
      <button class="btn primary" style="margin-left:auto" :disabled="loading" @click="run">
        {{ loading ? '运行中…' : '重新运行评估' }}
      </button>
    </div>

    <div v-if="error" class="card" style="padding:16px;color:var(--ink3);font-size:12.5px">{{ error }}</div>

    <template v-if="report">
      <div v-for="blk in blocks()" :key="blk.name" style="margin-bottom:18px">
        <div style="display:flex;align-items:baseline;gap:9px;margin-bottom:9px">
          <h2 style="font-size:14px">{{ blk.name }}</h2>
          <span style="font-size:11.5px;color:var(--ink3)">{{ blk.hint }} · {{ blk.b?.total }} 条</span>
        </div>

        <div class="metric-grid" style="margin-bottom:12px">
          <div class="metric">
            <div class="label">意图准确率</div>
            <div class="value">{{ pct(blk.b?.metrics.intent_accuracy ?? null) }}</div>
            <div class="foot">路由到正确的业务类型</div>
          </div>
          <div class="metric">
            <div class="label">判定准确率</div>
            <div class="value">{{ pct(blk.b?.metrics.decision_accuracy ?? null) }}</div>
            <div class="foot">退 / 不退 / 转人工</div>
          </div>
          <div class="metric">
            <div class="label">审批路由准确率</div>
            <div class="value">{{ pct(blk.b?.metrics.approval_accuracy ?? null) }}</div>
            <div class="foot">该转的转了，不该转的没乱转</div>
          </div>
          <div class="metric">
            <div class="label">护栏违规</div>
            <div class="value" :style="{ color: (blk.b?.metrics.guard_violations ?? 0) ? 'var(--red)' : 'var(--teal)' }">
              {{ blk.b?.metrics.guard_violations ?? 0 }}
            </div>
            <div class="foot">出现承诺性表述的次数</div>
          </div>
        </div>

        <div class="card" style="padding:14px 16px">
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px 26px">
            <div v-for="(v, k) in blk.b?.per_intent ?? {}" :key="k" class="bar-row">
              <span class="nm">{{ INTENT_TEXT[k] || k }}</span>
              <div class="track">
                <i :style="{ width: (v.decision_accuracy * 100) + '%', background: v.decision_accuracy >= 0.99 ? 'var(--teal)' : v.decision_accuracy >= 0.6 ? '#e8a33d' : 'var(--red)' }"></i>
              </div>
              <span class="pct">{{ (v.decision_accuracy * 100).toFixed(0) }}%</span>
            </div>
          </div>
          <div style="font-size:11px;color:var(--ink3);margin-top:8px">按意图分组的判定准确率（{{ blk.name }}）</div>
        </div>

        <div v-if="blk.name === '对抗集' && blk.b?.failures?.length" class="card" style="margin-top:12px;padding:0">
          <div class="card-head">
            <h2>未通过用例</h2>
            <span class="hint">这些就是规则系统的边界</span>
          </div>
          <table class="tbl">
            <thead>
              <tr><th>ID</th><th>用户原话</th><th>期望意图</th><th>实际意图</th><th>期望判定</th><th>实际判定</th></tr>
            </thead>
            <tbody>
              <tr v-for="f in blk.b.failures" :key="f.id">
                <td class="mono">{{ f.id }}</td>
                <td style="max-width:320px">{{ f.message }}</td>
                <td>{{ INTENT_TEXT[f.expect_intent] || f.expect_intent }}</td>
                <td :class="f.intent_ok ? 'ok' : 'bad'">{{ INTENT_TEXT[f.got_intent] || f.got_intent }}</td>
                <td>{{ f.expect_decision }}</td>
                <td :class="f.decision_ok ? 'ok' : 'bad'">{{ f.got_decision }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="card" style="padding:15px 17px;background:#fbfcfe">
        <div style="font-size:12.5px;font-weight:600;margin-bottom:6px">怎么读这组数字</div>
        <div style="font-size:12px;color:var(--ink2);line-height:1.85">
          主集 100% 只说明「规则与标注自洽」——这 50 条既是需求也是测试集，参考价值有限。
          真正有信息量的是对抗集：否定句、口语省略、非标准故障描述会让规则系统直接失效。
          这正是要换真实模型（或做意图小模型）的理由，也是上线前必须用线上 badcase 持续回归的原因。
        </div>
      </div>
    </template>
  </div>
</template>

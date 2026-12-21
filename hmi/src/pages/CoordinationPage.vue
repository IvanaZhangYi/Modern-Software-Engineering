<script setup>
import { computed, ref } from 'vue'
import { cabin, runScenario } from '../cabin'
import { AGENT_LABEL, SETTING_LABEL, formatSetting } from '../labels'

const agents = ['environment', 'safety', 'driver_monitor', 'passenger', 'assistant']
const online = name => cabin.connected && cabin.agents[name]
const labels = { PROPOSE: '提案', CFP: '征询', COUNTER_PROPOSE: '反提案', CANDIDATE: '候选',
  ACCEPT: '同意', REJECT: '拒绝', INFORM: '通知', CANCEL: '取消', SUBMIT: '提交', FALLBACK: '回退' }
const scenes = { normal: '常规', air: '换气', fatigue: '驾驶员疲劳', rest: '乘客休息' }
const outcomes = { executed: '已执行', unchanged: '已满足', rejected: '被拒绝', failed: '执行失败', timeout: '回执超时' }
const selected = ref('')
const sessions = computed(() => {
  const groups = new Map()
  for (const m of cabin.negotiations) {
    if (!groups.has(m.negotiation_id)) groups.set(m.negotiation_id, [])
    groups.get(m.negotiation_id).unshift(m)
  }
  return [...groups.values()].slice(0, 20)
})
const rows = computed(() => sessions.value.find(r => r[0].negotiation_id === selected.value) || sessions.value[0] || [])
const first = computed(() => rows.value[0])
const last = computed(() => rows.value.at(-1))
const decision = computed(() => cabin.decisions.find(d => d.plan_id === first.value?.plan_id &&
  d.device + '.' + d.action === first.value?.setting && d.stage && d.outcome !== 'merged'))
const time = ts => new Date(ts).toLocaleTimeString('zh-CN', { hour12: false })
function demo() {
  selected.value = ''
  runScenario('negotiation')
}
</script>

<template>
  <div class="workspace">
    <div class="panel online">
      <strong>智能体在线 {{ agents.filter(online).length }}/5</strong>
      <span v-for="a in agents" :key="a" :class="online(a) ? 'ok' : 'muted'">{{ online(a) ? '●' : '○' }} {{ AGENT_LABEL[a] }}</span>
      <button class="btn" :disabled="!online('simulator') || !online('coordinator')" @click="demo">运行协商演示</button>
    </div>
    <section class="panel history">
      <h2>最近协商</h2>
      <button v-for="[m] in sessions" :key="m.negotiation_id" :class="{ chosen: first === m }"
        @click="selected = m.negotiation_id">
        {{ SETTING_LABEL[m.setting] }}
        <small>{{ time(m.ts) }} · {{ m.negotiation_id.slice(-5) }}</small>
      </button>
      <span v-if="!first" class="muted">等待多方提案</span>
    </section>
    <section class="panel messages">
      <h2>{{ SETTING_LABEL[first?.setting] || '实时协商' }} · 消息记录</h2>
      <p v-if="!first" class="muted">运行协商演示，查看驾驶员疲劳与乘客调暗灯光的需求如何协调。</p>
      <article v-for="(m,i) in rows" :key="i">
        <small>第 {{ m.round }} 轮</small>
        <b>{{ AGENT_LABEL[m.sender] || m.sender }}</b>
        <span :class="['REJECT','CANCEL','FALLBACK'].includes(m.type) ? 'warn' : 'accent'">{{ labels[m.type] }}</span>
        <div>{{ m.detail }}
          <strong v-if="m.value != null"> · {{ formatSetting(m.setting,m.value) }}</strong>
          <span v-for="(pair,id) in m.bounds" :key="id"> · {{ pair.map(v => formatSetting(m.setting,v)).join(' – ') }}</span>
        </div>
      </article>
    </section>
    <aside class="panel">
      <h2>决策情境 · {{ scenes[first?.scene] || '等待提案' }}</h2>
      <div v-for="(w,i) in first?.weights" :key="i" class="weight">
        {{ ['驾驶员','乘客','环境','偏好'][i] }}
        <progress :value="w" max="1"></progress>{{ Math.round(w*100) }}%
      </div>
      <hr>
      <h2>仲裁与执行</h2>
      <template v-if="last">
        <p>{{ labels[last.type] }} <span class="muted" v-if="last.elapsed_ms != null"> · {{ last.elapsed_ms }} ms</span></p>
        <strong v-if="last.value != null" class="value">{{ formatSetting(last.setting,last.value) }}</strong>
        <p :class="['executed','unchanged'].includes(decision?.outcome) ? 'ok' : 'muted'">
          {{ outcomes[decision?.outcome] || (last.type === 'CANCEL' ? '已取消' : '暂无设备确认') }}
        </p>
        <small>方案 {{ first.plan_id }}</small>
      </template>
    </aside>
  </div>
</template>

<style scoped>
.workspace { display:grid; height:100%; gap:12px; grid-template-columns: 18% minmax(0,1fr) 26%; grid-template-rows:auto minmax(0,1fr); font-size:14px }
.online { display:flex; align-items:center; gap:16px; flex-wrap:wrap; grid-column:1/-1 }
.online button { margin-left:auto }
section,aside { overflow:auto }
.history button { background:transparent; border:1px solid transparent; border-radius:10px; text-align:left; width:100%; padding:10px }
.history button.chosen { background:var(--panel-2); border-color:var(--line-strong); color:var(--accent) }
small { color:var(--muted); font-size:12px }
.history small { display:block; margin-top:5px }
article { padding:10px 0; border-top:1px solid var(--line); line-height:1.6 }
article b { margin:0 12px }
article div { color:var(--muted); overflow-wrap:anywhere }
article strong,.accent,.value { color:var(--accent) }
.weight { display:grid; grid-template-columns:48px 1fr 40px; gap:8px; align-items:center; margin:14px 0 }
progress { width:100%; height:9px; accent-color:var(--accent) }
hr { margin:22px 0; border:0; border-top:1px solid var(--line) }
.value { font-size:26px }
@media(max-width:1000px){.workspace{display:flex;flex-direction:column;height:auto}section{max-height:420px}.online{gap:8px}}
</style>

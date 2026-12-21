<script setup>
import { computed } from 'vue'
import { cabin } from '../cabin'
import { AGENT_LABEL } from '../labels'
import DecisionLog from '../components/DecisionLog.vue'

const prefs = computed(() => Object.entries(cabin.preferences))
const PREF_LABEL = { target_temp: '主驾偏好温度', target_temp_passenger: '副驾偏好温度', playlist: '偏好音乐' }
const prefLabel = (k) => PREF_LABEL[k] || k.replace('accept.', '接受推荐·').replace('reject.', '拒绝推荐·')
const stats = computed(() => {
  const s = { merged: 0, executed: 0, failed: 0, timeout: 0, rejected: 0, unchanged: 0 }
  for (const d of cabin.decisions) s[d.outcome] = (s[d.outcome] || 0) + 1
  return s
})
const bySource = computed(() => {
  const m = {}
  for (const d of cabin.decisions) if (d.outcome !== 'unchanged') m[d.source] = (m[d.source] || 0) + 1
  return Object.entries(m).sort((a, b) => b[1] - a[1])
})
</script>

<template>
  <div class="logs">
    <DecisionLog class="log" />
    <div class="side">
      <div class="panel">
        <h2>最近 {{ cabin.decisions.length }} 次裁决</h2>
        <div class="stats">
          <div><b class="ok num">{{ stats.executed }}</b><span class="muted small">执行</span></div>
          <div><b class="num">{{ stats.merged }}</b><span class="muted small">合并</span></div>
          <div><b class="danger num">{{ stats.rejected }}</b><span class="muted small">拒绝</span></div>
          <div><b class="danger num">{{ stats.failed + stats.timeout }}</b><span class="muted small">未确认</span></div>
          <div><b class="num">{{ stats.unchanged }}</b><span class="muted small">无变化</span></div>
        </div>
        <ul class="src">
          <li v-for="[s, n] in bySource" :key="s"><span>{{ AGENT_LABEL[s] || s }}</span><span class="num">{{ n }}</span></li>
        </ul>
      </div>
      <div class="panel">
        <h2>学到的乘客偏好（SQLite preference 表）</h2>
        <ul class="src">
          <li v-for="[k, v] in prefs" :key="k"><span>{{ prefLabel(k) }}</span><span class="num">{{ v }}</span></li>
          <li v-if="!prefs.length" class="muted small">还没有偏好数据。确认推荐或明确调温后会更新。</li>
        </ul>
      </div>
    </div>
  </div>
</template>

<style scoped>
.logs { height: 100%; display: grid; grid-template-columns: 1.6fr 1fr; gap: 12px; min-height: 0; }
.log { min-height: 0; }
.side { display: flex; flex-direction: column; gap: 12px; min-height: 0; }
.stats { display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; text-align: center; }
.stats div { background: var(--panel-2); border-radius: 12px; padding: 8px; display: flex; flex-direction: column; }
.stats b { font-size: 24px; }
.src { list-style: none; margin: 10px 0 0; padding: 0; display: flex; flex-direction: column; gap: 6px; font-size: 13px; }
.src li { display: flex; justify-content: space-between; border-bottom: 1px dashed var(--line); padding-bottom: 4px; }
@media (max-width: 1000px) { .logs { height: auto; grid-template-columns: 1fr; } .log { min-height: 360px; } }
</style>

<script setup>
import { computed, ref } from 'vue'
import { cabin } from '../cabin'
import { AGENT_LABEL, PRIORITY_LABEL, SETTING_LABEL, formatSetting } from '../labels'

// limit：首页只显示最近几条
const props = defineProps({ limit: { type: Number, default: 0 }, title: { type: String, default: '仲裁决策日志' } })
const showUnchanged = ref(false)
const rows = computed(() => {
  const list = cabin.decisions.filter((d) => showUnchanged.value || d.outcome !== 'unchanged')
  return props.limit ? list.slice(0, props.limit) : list
})
const OUTCOME = { executed: '执行', merged: '合并', failed: '失败', timeout: '超时', rejected: '拒绝', unchanged: '无变化' }
const noteText = (d) => {
  if (!d.blocked_by) return d.note
  const by = `${AGENT_LABEL[d.blocked_by.source] || d.blocked_by.source}（${PRIORITY_LABEL[d.blocked_by.priority] || d.blocked_by.priority}）`
  return `被${by}占用${d.note.match(/，剩余.*/)?.[0] || ''}`
}
const time = (ts) => new Date(ts).toLocaleTimeString('zh-CN', { hour12: false })
</script>

<template>
  <div class="panel grow">
    <h2>
      {{ title }}
      <label class="toggle"><input type="checkbox" v-model="showUnchanged" /> 显示无变化</label>
    </h2>
    <ul class="scroll">
      <li v-for="d in rows" :key="d.decision_id" :class="d.outcome">
        <div class="head">
          <span class="outcome">{{ OUTCOME[d.outcome] }}</span>
          <span>{{ SETTING_LABEL[`${d.device}.${d.action}`] || `${d.device}.${d.action}` }}
            → {{ formatSetting(`${d.device}.${d.action}`, d.outcome === 'merged' || d.outcome === 'executed' ? d.value : d.requested_value) }}</span>
          <span class="muted t">{{ time(d.ts) }}</span>
        </div>
        <div class="muted small">
          {{ AGENT_LABEL[d.source] || d.source }} · {{ PRIORITY_LABEL[d.priority] || d.priority }} · {{ d.reason }}
        </div>
        <div v-if="d.note" class="small note">{{ noteText(d) }}</div>
      </li>
      <li v-if="!rows.length" class="muted">暂无决策</li>
    </ul>
  </div>
</template>

<style scoped>
.grow { flex: 1; min-height: 0; display: flex; flex-direction: column; }
h2 { display: flex; justify-content: space-between; align-items: center; }
.toggle { margin-left: auto; font-weight: 400; font-size: 12px; display: inline-flex; gap: 4px; align-items: center; }
ul { list-style: none; margin: 0; padding: 0; flex: 1; min-height: 0; display: flex; flex-direction: column; gap: 8px; }
li { border-left: 3px solid var(--line); padding: 4px 10px; }
li.executed { border-color: var(--ok); }
li.failed, li.timeout, li.rejected { border-color: var(--danger); }
.head { display: flex; gap: 8px; align-items: baseline; font-size: 14px; }
.outcome { font-weight: 700; }
li.merged .outcome, li.executed .outcome { color: var(--ok); }
li.failed .outcome, li.timeout .outcome, li.rejected .outcome { color: var(--danger); }
.t { margin-left: auto; font-size: 12px; }
.small { font-size: 12px; }
.note { color: var(--warn); }
</style>

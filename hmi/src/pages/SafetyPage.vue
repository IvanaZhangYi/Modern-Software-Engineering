<script setup>
import { cabin } from '../cabin'
import DriverCard from '../components/DriverCard.vue'
import SafetyCard from '../components/SafetyCard.vue'
import CameraPanel from '../components/CameraPanel.vue'

const time = (ts) => new Date(ts).toLocaleTimeString('zh-CN', { hour12: false })
const RULES = [
  ['正常', '评分 < 0.2，没有哈欠', 'ok'],
  ['轻度疲劳', '评分 ≥ 0.2 或打哈欠：语音提醒', 'warn'],
  ['中度疲劳', '评分 ≥ 0.4（PERCLOS 偏高 / 多次哈欠 / 点头 / 脱手）：降温、加大风量、调亮灯光，预警阈值放大 1.2 倍', 'warn'],
  ['重度疲劳 / 闭眼', '连续闭眼 ≥ 1.5 s 或评分 ≥ 0.7：红色告警 + 紧急语音', 'danger'],
]
</script>

<template>
  <div class="safety">
    <div class="col">
      <DriverCard detail />
      <CameraPanel mode="driver" />
      <div class="panel rules">
        <h2>疲劳分级与响应</h2>
        <ul>
          <li v-for="[name, desc, tone] in RULES" :key="name"><b :class="tone">{{ name }}</b><span class="muted">{{ desc }}</span></li>
        </ul>
      </div>
    </div>
    <div class="col">
      <SafetyCard />
      <div class="panel history">
        <h2>提醒记录</h2>
        <ul class="scroll">
          <li v-for="(a, i) in cabin.alerts" :key="i" :class="a.tone">
            <span class="muted num">{{ time(a.ts) }}</span> {{ a.text }}
          </li>
          <li v-if="!cabin.alerts.length" class="muted">暂无提醒。可在顶部切换"疲劳驾驶""碰撞预警"场景查看。</li>
        </ul>
      </div>
    </div>
  </div>
</template>

<style scoped>
.safety { height: 100%; display: grid; grid-template-columns: 1fr 1fr; gap: 12px; min-height: 0; }
.col { display: flex; flex-direction: column; gap: 12px; min-height: 0; overflow-y: auto; }
.col > * { flex-shrink: 0; }
.rules ul, .history ul { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; font-size: 13px; }
.rules li { display: grid; grid-template-columns: 110px 1fr; gap: 8px; }
.history { flex: 1; min-height: 0; display: flex; flex-direction: column; }
.history ul { flex: 1; min-height: 0; }
.history li { border-left: 3px solid var(--line); padding-left: 8px; }
.history li.warn { border-color: var(--warn); }
.history li.danger { border-color: var(--danger); }
.history li.info { border-color: var(--ok); }
@media (max-width: 1000px) { .safety { height: auto; grid-template-columns: 1fr; } .history { min-height: 240px; } }
</style>

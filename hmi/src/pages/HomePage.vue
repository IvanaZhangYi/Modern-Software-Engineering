<script setup>
import { computed } from 'vue'
import { cabin, ui } from '../cabin'
import { EMOTION_LABEL } from '../labels'
import DriverCard from '../components/DriverCard.vue'
import SafetyCard from '../components/SafetyCard.vue'
import DecisionLog from '../components/DecisionLog.vue'
import RecommendCards from '../components/RecommendCards.vue'

const t = computed(() => cabin.sensors.cabin_temp || {})
const co2 = computed(() => cabin.sensors.co2?.value)
const co2Tone = computed(() => (co2.value > 1000 ? 'danger' : co2.value > 800 ? 'warn' : 'ok'))
const seats = computed(() => cabin.sensors.seat_occupancy?.seats || [])
const SEAT_NAMES = ['主驾', '副驾', '后左', '后右']
const lastAgent = computed(() => cabin.agentSessions.at(-1))
</script>

<template>
  <div class="home">
    <DriverCard class="a" />
    <SafetyCard class="b" />
    <div class="panel c env">
      <h2>车内环境 <button class="link" @click="ui.page = 'cabin'">详情 ›</button></h2>
      <div class="zones">
        <div><span class="muted small">主驾</span><b class="num">{{ t.driver?.toFixed(1) ?? t.value?.toFixed(1) ?? '—' }}℃</b></div>
        <div><span class="muted small">副驾</span><b class="num">{{ t.passenger?.toFixed(1) ?? t.value?.toFixed(1) ?? '—' }}℃</b></div>
        <div><span class="muted small">CO₂</span><b class="num" :class="co2Tone">{{ co2 ?? '—' }}</b></div>
      </div>
      <div class="seats">
        <span v-for="(on, i) in seats" :key="i" class="seat" :class="{ on }">{{ SEAT_NAMES[i] }}</span>
      </div>
      <div class="muted small">
        乘客表情：{{ cabin.emotion?.face ? EMOTION_LABEL[cabin.emotion.emotion] || cabin.emotion.emotion : '未开启' }}
      </div>
    </div>
    <div class="panel d recs">
      <h2>推荐与主动服务 <span v-if="cabin.recommendations.length" class="badge warn">{{ cabin.recommendations.length }} 条待确认</span></h2>
      <div class="scroll fill"><RecommendCards inline /></div>
      <div v-if="lastAgent" class="agent small" @click="ui.page = 'assistant'">
        <span class="muted">智能助手：</span>{{ lastAgent.reply || '思考中…' }}
      </div>
    </div>
    <DecisionLog class="e" :limit="8" title="最近决策" />
  </div>
</template>

<style scoped>
.home {
  height: 100%; display: grid; gap: 12px;
  grid-template-columns: 1fr 1fr 1fr; grid-template-rows: auto minmax(0, 1fr);
  grid-template-areas: "a b c" "d e e";
}
.a { grid-area: a; } .b { grid-area: b; } .c { grid-area: c; } .d { grid-area: d; } .e { grid-area: e; }
.link { margin-left: auto; background: none; border: none; color: var(--accent); font-size: 12px; }
.zones { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
.zones div { background: var(--panel-2); border-radius: 12px; padding: 8px 10px; display: flex; flex-direction: column; gap: 2px; }
.zones b { font-size: 22px; font-weight: 600; }
.seats { display: flex; gap: 6px; margin: 10px 0 8px; }
.seat { flex: 1; text-align: center; padding: 4px 0; border-radius: 8px; border: 1px dashed var(--line); font-size: 12px; color: var(--muted); }
.seat.on { border-style: solid; border-color: var(--accent); color: var(--text); background: rgba(56, 182, 255, 0.1); }
.recs { display: flex; flex-direction: column; min-height: 0; }
.fill { flex: 1; min-height: 0; }
.agent {
  margin-top: 8px; padding: 8px 10px; border-radius: 10px; background: rgba(56, 182, 255, 0.1); cursor: pointer;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
@media (max-width: 1000px) {
  .home { height: auto; grid-template-columns: 1fr; grid-template-areas: "a" "b" "c" "d" "e"; grid-template-rows: none; }
  .e { min-height: 320px; }
}
</style>

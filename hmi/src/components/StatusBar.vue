<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import { cabin, runScenario, BROKER_URL } from '../cabin'
import { AGENT_LABEL, SCENARIO_LABEL } from '../labels'
import { voice } from '../voice'
import { banner } from '../alerts'

const now = ref(new Date())
const timer = setInterval(() => (now.value = new Date()), 1000)
onBeforeUnmount(() => clearInterval(timer))
const clock = computed(() => now.value.toLocaleTimeString('zh-CN', { hour12: false, hour: '2-digit', minute: '2-digit' }))

const SHOWN = ['arbiter', 'coordinator', 'assistant', 'environment', 'safety', 'passenger', 'driver_monitor', 'recorder', 'simulator', 'edge']
const agents = computed(() => SHOWN.filter((n) => n in cabin.agents)
  .map((n) => ({ name: n, label: AGENT_LABEL[n], online: cabin.agents[n] })))
const scenarios = computed(() => cabin.sim.scenarios?.length ? cabin.sim.scenarios : Object.keys(SCENARIO_LABEL))
const outside = computed(() => cabin.sensors.cabin_temp?.value)
</script>

<template>
  <header class="bar">
    <div class="clock num">{{ clock }}</div>
    <span class="badge" :class="cabin.connected ? 'ok' : 'danger'" :title="BROKER_URL">
      {{ cabin.connected ? 'MQTT 已连接' : 'MQTT 未连接' }}
    </span>
    <div class="agents">
      <span v-for="a in agents" :key="a.name" class="agent" :title="a.online ? '在线' : '离线'">
        <i class="dot" :class="{ on: a.online }" />{{ a.label }}
      </span>
    </div>
    <div class="right">
      <span v-if="outside != null" class="muted num">车内 {{ outside.toFixed(1) }}℃</span>
      <button class="btn voice" :class="{ active: voice.enabled }" title="语音播报提醒"
              @click="voice.enabled = !voice.enabled">{{ voice.enabled ? '播报开' : '播报关' }}</button>
      <label class="scenario">
        <span class="muted">场景</span>
        <select :value="cabin.sim.scenario" @change="runScenario($event.target.value)">
          <option v-for="s in scenarios" :key="s" :value="s">{{ SCENARIO_LABEL[s] || s }}</option>
        </select>
      </label>
    </div>
    <div v-if="banner && banner.tone !== 'danger'" class="strip" :class="banner.tone">{{ banner.text }}</div>
    <div v-else-if="cabin.sim.narration" class="narration">{{ cabin.sim.narration }}</div>
  </header>
</template>

<style scoped>
.bar {
  display: flex; align-items: center; gap: 14px; padding: 8px 4px 6px; flex-wrap: wrap; min-width: 0;
}
.clock { font-size: 22px; font-weight: 700; letter-spacing: 0.04em; }
.agents { display: flex; gap: 12px; flex-wrap: wrap; font-size: 12px; color: var(--muted); }
.agent { display: inline-flex; gap: 5px; align-items: center; }
.right { margin-left: auto; display: flex; gap: 12px; align-items: center; font-size: 13px; }
.voice { font-size: 12px; padding: 3px 10px; }
.scenario { display: flex; gap: 6px; align-items: center; }
select {
  background: var(--panel-2); color: var(--text); border: 1px solid var(--line); border-radius: 8px; padding: 4px 8px; font: inherit;
}
select option { background: var(--panel-solid); }
.strip {
  flex-basis: 100%; font-size: 13px; font-weight: 700; padding: 3px 12px; border-radius: 8px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.strip.warn { background: rgba(251, 191, 36, 0.92); color: #1b1300; }
.strip.info { background: rgba(56, 182, 255, 0.85); color: #fff; }
.narration {
  flex-basis: 100%; font-size: 12px; color: #bcd6ff; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
@media (max-width: 760px) {
  .agents { display: none; }
}
</style>

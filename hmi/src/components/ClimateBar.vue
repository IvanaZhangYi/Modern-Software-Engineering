<script setup>
import { computed } from 'vue'
import { cabin, requestAction } from '../cabin'
import { PLAYLIST_LABEL, PRIORITY_LABEL } from '../labels'
import Icon from './Icon.vue'

// 底部常驻空调条：所有操作都以"乘客指令"发给仲裁器，被占用时会在决策日志里看到被谁拦截
const d = computed(() => cabin.device)
const temp = (k) => d.value[`hvac.${k}`]
const zoneTemp = (k) => {
  const t = cabin.sensors.cabin_temp
  return t ? (k === 'set_temp' ? t.driver : t.passenger) ?? t.value : null
}
const hold = (key) => cabin.holds[key]

function stepTemp(k, delta) {
  const v = Math.min(30, Math.max(16, (temp(k) ?? 24) + delta))
  requestAction('hvac', k, v)
}
const stepFan = (delta) => requestAction('hvac', 'fan', Math.min(7, Math.max(0, (d.value['hvac.fan'] ?? 3) + delta)))
const toggleAir = () => requestAction('hvac', 'air_mode', d.value['hvac.air_mode'] === 'fresh' ? 'recirc' : 'fresh')
const cycleSeat = () => requestAction('seat_heater', 'level', ((d.value['seat_heater.level'] ?? 0) + 1) % 4)
const cycleMusic = () => {
  const order = ['off', 'light', 'energetic']
  requestAction('media', 'playlist', order[(order.indexOf(d.value['media.playlist'] ?? 'off') + 1) % order.length])
}
const stepVol = (delta) => requestAction('media', 'volume', Math.min(30, Math.max(0, (d.value['media.volume'] ?? 12) + delta)))
</script>

<template>
  <footer class="climate">
    <div v-for="(k, i) in ['set_temp', 'set_temp_passenger']" :key="k" class="zone" :class="i ? 'right' : 'left'">
      <div class="zone-label muted">{{ i ? '副驾' : '主驾' }}
        <span class="num">车内 {{ zoneTemp(k)?.toFixed(1) ?? '—' }}℃</span>
      </div>
      <div class="temp-ctl">
        <button class="arrow" @click="stepTemp(k, -0.5)"><Icon name="down" /></button>
        <div class="temp num">{{ temp(k)?.toFixed(1) ?? '—' }}<small>℃</small></div>
        <button class="arrow" @click="stepTemp(k, 0.5)"><Icon name="up" /></button>
      </div>
      <span v-if="hold(`hvac.${k}`)" class="hold">{{ PRIORITY_LABEL[hold(`hvac.${k}`).priority] }}占用 {{ hold(`hvac.${k}`).remaining_s }}s</span>
    </div>

    <div class="center">
      <div class="ctl">
        <button class="mini" @click="stepFan(-1)">−</button>
        <div class="tile"><Icon name="fan" /><span class="num">{{ d['hvac.fan'] ?? '—' }} 档</span></div>
        <button class="mini" @click="stepFan(1)">+</button>
      </div>
      <button class="tile btnlike" :class="{ on: d['hvac.air_mode'] === 'fresh' }" @click="toggleAir">
        <Icon :name="d['hvac.air_mode'] === 'fresh' ? 'fresh' : 'recirc'" />
        <span>{{ d['hvac.air_mode'] === 'fresh' ? '外循环' : '内循环' }}</span>
      </button>
      <button class="tile btnlike" :class="{ on: d['seat_heater.level'] > 0 }" @click="cycleSeat">
        <Icon name="seat" /><span>{{ d['seat_heater.level'] ? `加热 ${d['seat_heater.level']}` : '座椅加热' }}</span>
      </button>
      <div class="ctl">
        <button class="tile btnlike" :class="{ on: d['media.playlist'] && d['media.playlist'] !== 'off' }" @click="cycleMusic">
          <Icon name="music" /><span>{{ PLAYLIST_LABEL[d['media.playlist']] || '音乐' }}</span>
        </button>
        <div class="vol">
          <button class="mini" @click="stepVol(2)">+</button>
          <span class="num small">{{ d['media.volume'] ?? '—' }}</span>
          <button class="mini" @click="stepVol(-2)">−</button>
        </div>
      </div>
    </div>
  </footer>
</template>

<style scoped>
.climate {
  display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; gap: 12px;
  padding: 8px 18px; margin: 0 4px 8px; border-radius: 22px;
  background: linear-gradient(180deg, rgba(36, 66, 116, 0.6), rgba(14, 28, 56, 0.75));
  border: 1px solid var(--line); backdrop-filter: blur(14px); -webkit-backdrop-filter: blur(14px);
  box-shadow: 0 -6px 24px rgba(0, 0, 0, 0.25), inset 0 1px 0 rgba(255, 255, 255, 0.07);
}
.zone { display: flex; flex-direction: column; align-items: center; position: relative; }
.zone.left { order: 0; }
.center { order: 1; }
.zone.right { order: 2; }
.zone-label { font-size: 11px; display: flex; gap: 8px; }
.temp-ctl { display: flex; align-items: center; gap: 6px; }
.temp { font-size: 34px; font-weight: 300; min-width: 104px; text-align: center; line-height: 1.1; }
.temp small { font-size: 16px; margin-left: 2px; color: var(--muted); }
.arrow { background: none; border: none; color: var(--accent); padding: 4px; border-radius: 8px; }
.arrow:hover { background: var(--panel-2); }
.hold { position: absolute; bottom: -12px; font-size: 10px; color: var(--warn); white-space: nowrap; }
.center {
  display: flex; gap: 10px; align-items: center; padding: 6px 12px; border-radius: 18px;
  background: rgba(8, 18, 40, 0.45); border: 1px solid var(--line);
}
.ctl { display: flex; align-items: center; gap: 4px; }
.tile {
  display: flex; flex-direction: column; align-items: center; gap: 2px; font-size: 11px; min-width: 64px; color: var(--muted);
  padding: 4px 6px; border-radius: 12px;
}
.tile :deep(svg) { color: var(--text); }
.btnlike { background: none; border: 1px solid transparent; }
.btnlike:hover { border-color: var(--line); }
.btnlike.on { color: var(--accent); border-color: rgba(56, 182, 255, 0.4); background: rgba(56, 182, 255, 0.12); }
.btnlike.on :deep(svg) { color: var(--accent); }
.mini {
  width: 24px; height: 24px; border-radius: 50%; border: 1px solid var(--line); background: var(--panel-2);
  display: grid; place-items: center; font-size: 14px; line-height: 1; padding: 0;
}
.vol { display: flex; flex-direction: column; align-items: center; gap: 1px; }
@media (max-width: 1000px) {
  .climate { grid-template-columns: 1fr 1fr; }
  .center { grid-column: 1 / -1; grid-row: 2; order: 3; justify-content: center; flex-wrap: wrap; }
  .temp { font-size: 26px; min-width: 80px; }
}
</style>

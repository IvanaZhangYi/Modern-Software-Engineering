<script setup>
import { computed } from 'vue'
import { cabin } from '../cabin'
import { SETTING_LABEL, PRIORITY_LABEL, formatSetting } from '../labels'

const SHOWN = ['hvac.set_temp', 'hvac.set_temp_passenger', 'hvac.fan', 'hvac.air_mode', 'seat_heater.level', 'cabin_light.brightness',
  'media.playlist', 'media.volume']

const settings = computed(() => SHOWN.map((key) => ({
  key,
  label: SETTING_LABEL[key],
  value: formatSetting(key, cabin.device[key]),
  hold: cabin.holds[key],
})))

const s = (name) => cabin.sensors[name]?.value
const zone = (k) => (cabin.sensors.cabin_temp?.[k] ?? s('cabin_temp'))?.toFixed(1) ?? '—'
const co2Tone = computed(() => (s('co2') > 1000 ? 'danger' : s('co2') > 800 ? 'warn' : ''))
const seats = computed(() => cabin.sensors.seat_occupancy?.seats || [])
const SEAT_NAMES = ['主驾', '副驾', '后左', '后右']
</script>

<template>
  <div class="panel grow">
    <h2>车内环境</h2>
    <div class="sensors">
      <div><span class="muted">主驾温区</span><b>{{ zone('driver') }}℃</b></div>
      <div><span class="muted">副驾温区</span><b>{{ zone('passenger') }}℃</b></div>
      <div><span class="muted">湿度</span><b>{{ s('humidity') ?? '—' }}%</b></div>
      <div><span class="muted">CO₂</span><b :class="co2Tone">{{ s('co2') ?? '—' }} ppm</b></div>
      <div><span class="muted">环境光</span><b>{{ s('ambient_light') ?? '—' }} lux</b></div>
    </div>
    <div class="seats">
      <span v-for="(on, i) in seats" :key="i" class="seat" :class="{ on }">{{ SEAT_NAMES[i] }}</span>
    </div>

    <div v-if="cabin.preferences.target_temp != null" class="pref muted">
      学到的偏好温度：主驾 {{ Number(cabin.preferences.target_temp).toFixed(1) }}℃
      <template v-if="cabin.preferences.target_temp_passenger != null">
        · 副驾 {{ Number(cabin.preferences.target_temp_passenger).toFixed(1) }}℃</template>
    </div>

    <h2 class="sub">执行器（仲裁后）</h2>
    <ul class="settings">
      <li v-for="item in settings" :key="item.key">
        <span class="muted">{{ item.label }}</span>
        <span class="value">{{ item.value }}</span>
        <span v-if="item.hold" class="badge" :title="`占用者：${item.hold.source}`">
          {{ PRIORITY_LABEL[item.hold.priority] }}占用 {{ item.hold.remaining_s }}s
        </span>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.grow { flex: 1; }
.sensors { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
.sensors div { background: var(--panel-2); border-radius: 10px; padding: 10px 12px; display: flex; flex-direction: column; gap: 4px; }
.sensors div { padding: 8px 10px; }
.sensors b { font-size: 22px; font-variant-numeric: tabular-nums; }
.seats { display: flex; gap: 8px; margin: 12px 0 4px; }
.seat { flex: 1; text-align: center; padding: 6px 0; border-radius: 8px; border: 1px dashed var(--line); font-size: 13px; color: var(--muted); }
.seat.on { border-style: solid; border-color: var(--accent); color: var(--text); }
.sub { margin-top: 18px; }
.pref { font-size: 13px; margin-top: 8px; }
.settings { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: 1fr 1fr; gap: 8px 18px; }
.settings li { display: grid; grid-template-columns: 90px 1fr auto; align-items: center; gap: 10px; }
.value { font-size: 17px; font-weight: 600; font-variant-numeric: tabular-nums; }
</style>

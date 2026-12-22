<script setup>
import { computed } from 'vue'
import { cabin } from '../cabin'

const radar = computed(() => {
  const r = cabin.sensors.front_radar
  return cabin.alert.level !== 'fault' && Number.isFinite(r?.distance_m) && r.distance_m > 0
    && Number.isFinite(r.closing_speed_mps) ? r : {}
})
const level = computed(() => cabin.alert.level || 'none')
const ttcText = computed(() => {
  const d = radar.value.distance_m, v = radar.value.closing_speed_mps
  if (d == null) return '—'
  if (!(v > 0.1)) return '∞'
  return (d / v).toFixed(1) + ' s'
})
const label = { fault: '雷达异常', none: '安全', warning: '注意前车', critical: '碰撞风险' }
const tone = { fault: 'warn', none: 'ok', warning: 'warn', critical: 'danger' }
</script>

<template>
  <div class="panel">
    <h2>前向安全</h2>
    <div class="row">
      <div class="state" :class="tone[level]">{{ label[level] }}</div>
      <div class="ttc"><span class="muted">TTC</span> {{ ttcText }}</div>
    </div>
    <div class="grid">
      <span class="muted">前车距离</span><span>{{ radar.distance_m?.toFixed(1) ?? '—' }} m</span>
      <span class="muted">接近速度</span><span>{{ radar.closing_speed_mps?.toFixed(1) ?? '—' }} m/s</span>
      <span class="muted">预警阈值</span>
      <span>
        {{ cabin.alert.warn_ttc_s ?? 4.0 }} s / {{ cabin.alert.critical_ttc_s ?? 3.0 }} s
        <span v-if="(cabin.alert.warn_ttc_s ?? 4) > 4" class="badge warn">驾驶员分心，已提前</span>
      </span>
      <span class="muted">安全带</span>
      <span :class="{ danger: cabin.device['seatbelt.pretension'] }">
        {{ cabin.uncertain.includes('seatbelt.pretension') ? '待核实' : cabin.device['seatbelt.pretension'] ? '已预紧' : '正常' }}
      </span>
    </div>
  </div>
</template>

<style scoped>
.row { display: flex; justify-content: space-between; align-items: baseline; }
.state { font-size: 28px; font-weight: 700; }
.ttc { font-size: 22px; font-variant-numeric: tabular-nums; }
.grid { display: grid; grid-template-columns: auto 1fr; gap: 6px 16px; margin-top: 12px; font-size: 14px; }
</style>

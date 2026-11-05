<script setup>
import { computed } from 'vue'
import { cabin } from '../cabin'
import { DRIVER_LABEL, FATIGUE_GRADE } from '../labels'

const props = defineProps({ detail: Boolean })

const grade = computed(() => cabin.driver.fatigue_grade ?? 0)
const calibrating = computed(() => cabin.driverCameraActive && cabin.driverCameraCalibrating)
const stopped = computed(() => cabin.driver.source === 'browser' && !cabin.driverCameraActive)
const tone = computed(() => {
  if (calibrating.value || stopped.value) return 'muted'
  if (cabin.driver.level === 'asleep' || grade.value >= 3) return 'danger'
  if (cabin.driver.level === 'distracted' || grade.value >= 1) return 'warn'
  return 'ok'
})
const title = computed(() => calibrating.value ? '正在标定…' : stopped.value ? '监测已停止'
  : cabin.driver.level === 'distracted' ? DRIVER_LABEL.distracted
  : cabin.driver.fatigue_label || FATIGUE_GRADE[grade.value] || DRIVER_LABEL[cabin.driver.level])
const grip = computed(() => cabin.sensors.steering_grip)
// 真实 DMS 发布的指标（仿真数据没有这些字段）
const metrics = computed(() => {
  const d = cabin.driver
  if (d.simulated !== false || calibrating.value || stopped.value) return []
  if (d.face === false) return [['人脸', '未检测到']]
  return [
    ['EAR', d.ear], ['PERCLOS', d.perclos], ['MAR', d.mar], ['闭眼', `${d.eyes_closed_s ?? 0} s`],
    ['偏航', d.yaw != null ? `${d.yaw}°` : '—'], ['俯仰', d.pitch != null ? `${d.pitch}°` : '—'],
    ['哈欠', d.yawns], ['推理', d.infer_ms != null ? `${d.infer_ms} ms` : '—'],
  ]
})
</script>

<template>
  <div class="panel">
    <h2>驾驶员状态
      <span v-if="calibrating" class="badge warn">摄像头标定中</span>
      <span v-else-if="stopped" class="badge">等待新数据</span>
      <span v-else-if="cabin.driver.simulated" class="badge">仿真数据</span>
      <span v-else-if="cabin.driver.simulated === false" class="badge ok">摄像头 DMS</span>
    </h2>
    <div class="state" :class="tone">{{ title }}</div>
    <div v-if="!calibrating && !stopped" class="grades">
      <div v-for="(g, i) in FATIGUE_GRADE" :key="g" class="seg" :class="[{ on: i <= grade }, `g${i}`]">
        <i /><span>{{ g }}</span>
      </div>
    </div>
    <div v-if="!calibrating && !stopped" class="meta muted small">
      <span v-if="cabin.driver.score != null">疲劳评分 <b class="num">{{ cabin.driver.score }}</b></span>
      <span v-if="cabin.driver.hands_off" class="badge warn">双手脱离方向盘</span>
      <span v-if="grip">握力 左 {{ grip.left_n }} N · 右 {{ grip.right_n }} N</span>
    </div>
    <div v-if="props.detail && metrics.length" class="metrics">
      <span v-for="[k, v] in metrics" :key="k"><span class="muted">{{ k }}</span> <b class="num">{{ v ?? '—' }}</b></span>
    </div>
  </div>
</template>

<style scoped>
.state { font-size: 28px; font-weight: 700; }
.grades { display: grid; grid-template-columns: repeat(4, 1fr); gap: 4px; margin: 10px 0 8px; }
.seg { display: flex; flex-direction: column; gap: 4px; font-size: 11px; color: var(--muted); }
.seg i { height: 6px; border-radius: 3px; background: var(--panel-2); }
.seg.on.g0 i { background: var(--ok); }
.seg.on.g1 i { background: #a3e635; }
.seg.on.g2 i { background: var(--warn); }
.seg.on.g3 i { background: var(--danger); }
.seg.on span { color: var(--text); }
.meta { display: flex; flex-wrap: wrap; gap: 6px 12px; align-items: center; }
.metrics { display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px 10px; margin-top: 10px; font-size: 12px; }
</style>

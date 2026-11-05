<script setup>
import { computed } from 'vue'
import { cabin, controlEmotionService } from '../cabin'
import CameraPanel from './CameraPanel.vue'

const service = computed(() => cabin.emotionService)
const ready = computed(() => cabin.connected && cabin.agents.passenger && service.value)
const progress = computed(() => {
  if (!ready.value) return '等待乘客服务连接'
  if (service.value.reset_error) return service.value.reset_error
  if (service.value.resetting) return '正在关闭音乐、恢复灯光…'
  if (service.value.pending) return '请先确认或拒绝已有推荐'
  if (service.value.cooldown_remaining_s) return `冷却中，剩余 ${service.value.cooldown_remaining_s} 秒`
  return service.value.mode === 'demo' ? `负面情绪 ${service.value.recent_hits}/2 次` : '同一种负面情绪持续 6 秒后触发'
})
</script>

<template>
  <CameraPanel mode="passenger">
    <div class="service-controls">
      <label>主动服务
        <select :value="service?.mode || 'normal'" :disabled="!ready" @change="controlEmotionService({ mode: $event.target.value })">
          <option value="normal">常规模式</option>
          <option value="demo">演示模式</option>
        </select>
      </label>
      <button class="btn" :disabled="!ready || service?.resetting" @click="controlEmotionService({ reset: true })">{{ service?.mode === 'demo' ? '重置演示' : '重置触发' }}</button>
    </div>
    <p class="service-help muted">
      {{ service?.mode === 'demo' ? '8 秒内最近 3 次识别中，2 次负面情绪即可触发；冷却 10 秒，拒绝后 20 秒。' : '同一种情绪触发后冷却 5 分钟，拒绝后 10 分钟。' }}
    </p>
    <p class="service-help" role="status">{{ progress }}</p>
    <p class="service-help muted">{{ service?.mode === 'demo' ? '重置演示会清除本轮卡片、识别计数与冷却，关闭音乐并将灯光恢复到 70%，随后可重新演示。' : '重置触发会清除识别计数与冷却。' }}</p>
  </CameraPanel>
</template>

<style scoped>
.service-controls { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
label { display: flex; align-items: center; gap: 8px; font-size: 12px; }
select { color: var(--text); background: var(--panel-solid); border: 1px solid var(--line-strong); border-radius: 8px; font: inherit; padding: 6px; }
.btn { font-size: 12px; min-height: 32px; padding: 6px 10px; }
:disabled { cursor: default; color: var(--muted); }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.service-help { margin: 6px 0 0; font-size: 12px; line-height: 1.5; overflow-wrap: anywhere; }
</style>

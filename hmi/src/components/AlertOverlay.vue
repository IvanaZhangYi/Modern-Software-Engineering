<script setup>
import { watch } from 'vue'
import { cabin } from '../cabin'
import { banner, fatigueGrade as grade } from '../alerts'
import { speak } from '../voice'

// 浏览器要求用户先与页面交互才能播放声音：点击页面任意处后蜂鸣和语音生效
let audio
window.addEventListener('pointerdown', () => { audio ||= new AudioContext() }, { once: true })

function beep(freq, ms) {
  if (!audio) return
  const osc = audio.createOscillator()
  const gain = audio.createGain()
  osc.frequency.value = freq
  gain.gain.value = 0.15
  osc.connect(gain).connect(audio.destination)
  osc.start()
  osc.stop(audio.currentTime + ms / 1000)
}

// 四级疲劳的语音提醒；同一级别 20 秒内不重复，重度提醒 8 秒内不重复并打断其他播报
const FATIGUE_SPEECH = {
  1: ['您有些疲劳了，请注意休息。', {}],
  2: ['您已中度疲劳，建议在前方服务区休息。已为您降低主驾温度并调亮灯光。', {}],
  3: ['危险！请立即睁眼注意路况！', { urgent: true, cooldownMs: 8000 }],
}
watch(grade, (g, old) => {
  if (g > (old ?? 0) && FATIGUE_SPEECH[g]) {
    const [text, opts] = FATIGUE_SPEECH[g]
    speak(`fatigue-${g}`, text, opts)
  }
  if (g >= 3) beep(1000, 600)
  else if (g === 2 && g > (old ?? 0)) beep(600, 200)
})
watch(() => cabin.driver.level, (lv) => {
  if (lv === 'distracted') speak('distracted', '请注意前方道路。')
})
watch(() => cabin.alert.level, (lv) => {
  if (lv === 'critical') { beep(1200, 400); speak('collision', '前方碰撞危险，请立即制动！', { urgent: true, cooldownMs: 5000 }) }
  else if (lv === 'warning') { beep(800, 150); speak('collision-warn', '注意前车距离。', { cooldownMs: 10000 }) }
})
</script>

<template>
  <!-- 只有危险级别用浮层；提醒级别显示在状态栏下方的提示条里（StatusBar），不挡页面 -->
  <transition name="fade">
    <div v-if="banner?.tone === 'danger'" class="banner danger">{{ banner.text }}</div>
  </transition>
</template>

<style scoped>
.banner {
  position: fixed; left: calc(50% + 42px); top: 58px; transform: translateX(-50%);
  padding: 10px 26px; border-radius: 14px; font-size: 19px; font-weight: 700;
  box-shadow: 0 8px 30px rgba(0, 0, 0, 0.5); z-index: 10; width: max-content; max-width: calc(100vw - 120px); text-align: center;
}
.banner.danger { background: var(--danger); color: #fff; animation: pulse 0.9s infinite alternate; }
@keyframes pulse { to { box-shadow: 0 0 0 8px rgba(255, 93, 108, 0.25), 0 8px 30px rgba(0, 0, 0, 0.5); } }
.fade-enter-active, .fade-leave-active { transition: opacity 0.2s; }
.fade-enter-from, .fade-leave-to { opacity: 0; }
@media (max-width: 760px) { .banner { left: 50%; font-size: 16px; } }
</style>

// 语音播报：用浏览器 speechSynthesis 读出中文提醒。同一条提醒有冷却时间，避免状态反复刷新时刷屏。
import { reactive } from 'vue'

export const voice = reactive({ enabled: true })

const COOLDOWN_MS = 20000
const last = new Map() // key -> 上次播报时间

function zhVoice() {
  return speechSynthesis.getVoices().find((v) => v.lang?.toLowerCase().startsWith('zh'))
}

// key 用来区分不同的提醒（例如 fatigue-2），urgent 会打断正在播报的内容
export function speak(key, text, { urgent = false, cooldownMs = COOLDOWN_MS } = {}) {
  if (!voice.enabled || !('speechSynthesis' in window)) return false
  const now = Date.now()
  if (now - (last.get(key) || 0) < cooldownMs) return false
  last.set(key, now)
  if (urgent) speechSynthesis.cancel()
  const u = new SpeechSynthesisUtterance(text)
  u.lang = 'zh-CN'
  u.rate = urgent ? 1.15 : 1.0
  const v = zhVoice()
  if (v) u.voice = v
  speechSynthesis.speak(u)
  return true
}

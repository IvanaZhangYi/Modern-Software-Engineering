// 当前最需要提醒的内容（AlertOverlay 显示危险级别浮层，StatusBar 显示提醒级别的提示条）
import { computed } from 'vue'
import { cabin } from './cabin'

export const fatigueGrade = computed(() => cabin.driver.fatigue_grade
  ?? (cabin.driver.level === 'asleep' ? 3 : cabin.driver.level === 'tired' ? 2 : 0))

export const banner = computed(() => {
  if (cabin.alert.level === 'critical') return { tone: 'danger', text: cabin.alert.message }
  if (cabin.alert.level === 'warning') return { tone: 'warn', text: cabin.alert.message }
  if (fatigueGrade.value >= 3) return { tone: 'danger', text: '检测到闭眼 / 重度疲劳，请立即注意路况！' }
  if (fatigueGrade.value === 2) return { tone: 'warn', text: '您已中度疲劳，建议就近休息。已为您降低主驾温度并调亮灯光' }
  if (cabin.driver.level === 'distracted') return { tone: 'warn', text: '请注意前方道路' }
  if (fatigueGrade.value === 1) return { tone: 'info', text: '有些疲劳了，注意休息' }
  return null
})

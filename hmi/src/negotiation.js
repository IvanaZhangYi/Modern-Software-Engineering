// 终态以仲裁器为准，协商中心的 INFORM 可能稍后才到。
export const terminal = rows => rows.find(m => ['SUBMIT', 'FALLBACK', 'CANCEL'].includes(m.type))

export function summarize(groups) {
  let total = 0, submitted = 0, checked = 0, violations = 0, elapsed = 0, timed = 0
  for (const group of groups) {
    const end = terminal(group)
    if (!end || end.type === 'CANCEL') continue
    total++
    if (end.type === 'SUBMIT') submitted++
    if (Number.isFinite(end.elapsed_ms)) {
      elapsed += end.elapsed_ms
      timed++
    }
    const driver = group.find(m => m.sender === 'driver_monitor' && m.type === 'COUNTER_PROPOSE')
    const ranges = Object.values(driver?.bounds || {})
    if (Number.isFinite(end.value) && ranges.length && ranges.every(pair => pair.every(Number.isFinite))) {
      checked++
      if (ranges.some(([lo, hi]) => end.value < lo || end.value > hi)) violations++
    }
  }
  const rate = (n, d) => d ? +(100 * n / d).toFixed(1) + '%' : '—'
  return [
    ['协商达成', rate(submitted, total), submitted + '/' + total],
    ['优先级回退', rate(total - submitted, total), (total - submitted) + '/' + total],
    ['驾驶员约束违反', rate(violations, checked), violations + '/' + checked],
    ['平均仲裁耗时', timed ? Math.round(elapsed / timed) + ' ms' : '—', timed + ' 次']
  ]
}

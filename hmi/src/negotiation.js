// 终态以仲裁器为准，协商中心的 INFORM 可能稍后才到。
export const terminal = rows => rows.find(m => ['SUBMIT', 'FALLBACK', 'CANCEL'].includes(m.type))

// 每个已仲裁会话计一次。任一其他参与者的原始目标越界即为提案冲突。
export function driverCheck(rows) {
  const driver = rows.find(m => m.sender === 'driver_monitor' && m.type === 'COUNTER_PROPOSE')
  const ranges = Object.values(driver?.bounds || {})
  if (!ranges.length || !ranges.every(pair => Array.isArray(pair) && pair.length === 2 &&
      pair.every(Number.isFinite) && pair[0] <= pair[1])) return null
  const lo = Math.max(...ranges.map(pair => pair[0]))
  const hi = Math.min(...ranges.map(pair => pair[1]))
  const outside = value => value < lo || value > hi
  const proposals = rows.filter(m => m.type === 'PROPOSE' && m.sender !== 'driver_monitor' && Number.isFinite(m.value))
  const end = terminal(rows)
  return { lo, hi, hasProposals:proposals.length > 0, conflicts:proposals.filter(m => outside(m.value)),
    violation:end && end.type !== 'CANCEL' && Number.isFinite(end.value) ? outside(end.value) : null }
}

export function summarize(groups) {
  let compared = 0, conflicts = 0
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
    const check = driverCheck(group)
    if (check && check.violation !== null) {
      checked++
      if (check.violation) violations++
      if (check.hasProposals) {
        compared++
        if (check.conflicts.length) conflicts++
      }
    }
  }
  const rate = (n, d) => d ? +(100 * n / d).toFixed(1) + '%' : '—'
  return [
    ['协商达成', rate(submitted, total), submitted + '/' + total],
    ['优先级回退', rate(total - submitted, total), (total - submitted) + '/' + total],
    ['提案违反驾驶员约束', rate(conflicts, compared), conflicts + '/' + compared],
    ['仲裁后违反驾驶员约束', rate(violations, checked), violations + '/' + checked],
    ['平均仲裁耗时', timed ? Math.round(elapsed / timed) + ' ms' : '—', timed + ' 次']
  ]
}

// 一个联合方案可能同时协调风量和灯光，每个设置项独立串联。
export function roundsFor(groups, selected) {
  if (!selected?.plan_id) return []
  return groups.filter(([m]) => m.plan_id === selected.plan_id && m.setting === selected.setting)
    .sort(([a], [b]) => (a.attempt || 1) - (b.attempt || 1))
    .map(rows => {
      const first = rows[0]
      const rejected = rows.find(m => m.type === 'REJECT')
      const retry = rows.find(m => m.type === 'RETRY')
      const end = terminal(rows)
      return { id:first.negotiation_id, attempt:first.attempt || 1,
        candidate:rows.find(m => m.type === 'CANDIDATE')?.value,
        rejected, retry, end }
    })
}

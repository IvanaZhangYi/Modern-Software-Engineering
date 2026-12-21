import test from 'node:test'
import assert from 'node:assert/strict'
import { roundsFor, summarize, terminal } from '../src/negotiation.js'

test('统计区分回退、取消、缺失约束和迟到消息', () => {
  const driver = { type:'COUNTER_PROPOSE', sender:'driver_monitor', bounds:{a:[60,70]} }
  const rows = [driver, {type:'FALLBACK',value:80,elapsed_ms:120}, {type:'INFORM'}]
  assert.equal(terminal(rows).type, 'FALLBACK')
  const groups = [rows, [driver,{type:'SUBMIT',value:70,elapsed_ms:160}],
    [{type:'SUBMIT',value:80}], [driver], [{type:'CANCEL'}]]
  assert.deepEqual(summarize(groups).map(r => r[1]), ['66.7%', '33.3%', '—', '50%', '140 ms'])
  assert.ok(summarize([]).every(r => r[1] === '—'))
})

test('重协商按轮次串联，隔离同方案其他设备与其他方案', () => {
  const row = { plan_id:'a', setting:'light', attempt:1, negotiation_id:'first' }
  const groups = [
    [{...row, attempt:3, negotiation_id:'last', type:'SUBMIT', value:60}],
    [{...row, setting:'fan'}], [{...row, plan_id:'b'}],
    [{...row, attempt:2, negotiation_id:'middle', type:'RETRY'}],
    [row, {type:'REJECT', sender:'passenger'}, {type:'RETRY'}]
  ]
  const rounds = roundsFor(groups, row)
  assert.deepEqual(rounds.map(r => r.id), ['first','middle','last'])
  assert.equal(rounds[0].rejected.sender, 'passenger')
  assert.equal(rounds[2].end.value, 60)
})

test('强冲突按会话计一次，优先级回退后单独检查最终值', () => {
  const driver = { type:'COUNTER_PROPOSE', sender:'driver_monitor', bounds:{light:[70,90]} }
  const proposal = { type:'PROPOSE', sender:'passenger', value:10 }
  const fallback = [driver, proposal, {...proposal, sender:'environment', value:50}, {type:'FALLBACK', value:80}]
  const normal = [driver, {...proposal, value:70}, {type:'SUBMIT', value:90}]
  const rate = groups => summarize(groups).slice(0,4).map(row => row[2])
  assert.deepEqual(rate([fallback,normal,[driver,proposal,{type:'RETRY'}]]), ['1/2','1/2','1/2','0/2'])
  assert.deepEqual(rate([[driver,proposal,{type:'FALLBACK',value:60}]]), ['0/1','1/1','1/1','1/1'])
})

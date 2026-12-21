import test from 'node:test'
import assert from 'node:assert/strict'
import { summarize, terminal } from '../src/negotiation.js'

test('统计区分回退、取消、缺失约束和迟到消息', () => {
  const driver = { type:'COUNTER_PROPOSE', sender:'driver_monitor', bounds:{a:[60,70]} }
  const rows = [driver, {type:'FALLBACK',value:80,elapsed_ms:120}, {type:'INFORM'}]
  assert.equal(terminal(rows).type, 'FALLBACK')
  const groups = [rows, [driver,{type:'SUBMIT',value:70,elapsed_ms:160}],
    [{type:'SUBMIT',value:80}], [driver], [{type:'CANCEL'}]]
  assert.deepEqual(summarize(groups).map(r => r[1]), ['66.7%', '33.3%', '50%', '140 ms'])
  assert.ok(summarize([]).every(r => r[1] === '—'))
})

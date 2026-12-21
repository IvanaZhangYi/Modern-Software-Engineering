<script setup>
import { computed, ref, watch, onMounted, onUnmounted } from 'vue'
import { cabin, runScenario } from '../cabin'
import { AGENT_LABEL, SETTING_LABEL, formatSetting } from '../labels'

import { terminal, summarize, roundsFor, driverCheck } from '../negotiation'

const demos = [
  { id:'negotiation', label:'疲劳调光', info:'驾驶员需要提神照明，副驾希望调暗灯光' },
  { id:'neg_rest', label:'乘客休息', info:'副驾准备休息，与环境智能体协商亮度' },
  { id:'neg_air', label:'空气质量', info:'二氧化碳浓度升高，乘客与环境智能体共同调整风量' },

]
const fallbackDemo = { id:'neg_conflict', label:'强冲突回退', info:'乘客要求关灯（10%），低于驾驶员亮度下限。无共同范围时，优先采用驾驶员目标。' }
const retryDemo = { id:'neg_retry', label:'动态重协商', info:'乘客在投票时将亮度上限收紧到 40%，再让步至 55%、70%，三方重新确认。' }
const scenario = ref(demos[0])
const lightTarget = ref(80)
const adjustable = computed(() => ['negotiation','neg_conflict'].includes(scenario.value.id))
const supported = d => !cabin.sim?.scenarios?.length || cabin.sim.scenarios.includes(d.id)
const stats = computed(() => summarize(sessions.value))
// AutoTherm validation.csv · 30 秒窗口，严格中性，按参与者等权。
const bands = [
  {"low": 22.0, "high": 26.0, "coverage": 0.359497, "neutral_given_inside": 0.375059},
  {"low": 23.0, "high": 25.0, "coverage": 0.219551, "neutral_given_inside": 0.334559},
  {"low": 23.55149, "high": 27.55149, "coverage": 0.203526, "neutral_given_inside": 0.15954},
  {"low": 18.25516, "high": 29.4877, "coverage": 0.883849, "neutral_given_inside": 0.286869}
]
const thermal = ref(false)
const band = ref(bands[0])
const now = ref(Date.now())
let clock
onMounted(() => { clock = setInterval(() => { now.value = Date.now() }, 1000) })
onUnmounted(() => clearInterval(clock))
const degrees = v => Number.isFinite(v) ? Number(v.toFixed(2)) + '℃' : '—'
const zones = computed(() => {
  const sample = cabin.sensors.cabin_temp
  const fresh = cabin.connected && Number.isFinite(sample?.ts) && Math.abs(now.value - sample.ts) < 5000
  const { low, high } = band.value
  return ['driver', 'passenger'].map((key,i) => {
    const suffix = i ? '_passenger' : ''
    const action = 'hvac.set_temp' + suffix
    const v = fresh ? sample[key] : null
    const status = !cabin.connected ? '连接已断开' : !Number.isFinite(v) ? '等待最新读数'
      : v < low ? '低于观察区间' : v > high ? '高于观察区间' : '处于观察区间内'
    return { label: i ? '副驾' : '主驾', v, status,
      set: cabin.connected && !cabin.uncertain.includes(action) ? cabin.device[action] : null,
      pref: cabin.preferences['target_temp' + suffix] }
  })
})
const percent = v => (v * 100).toFixed(2) + '%'
const agents = ['environment', 'safety', 'driver_monitor', 'passenger', 'assistant']
const online = name => cabin.connected && cabin.agents[name]
const labels = { RETRY:'重新征询', PROPOSE: '提案', CFP: '征询', COUNTER_PROPOSE: '反提案', CANDIDATE: '候选',
  ACCEPT: '同意', REJECT: '拒绝', INFORM: '通知', CANCEL: '取消', SUBMIT: '提交', FALLBACK: '回退' }
const scenes = { normal: '常规', air: '换气', fatigue: '驾驶员疲劳', rest: '乘客休息' }
const outcomes = { executed: '已执行', unchanged: '已满足', rejected: '被拒绝', failed: '执行失败', timeout: '回执超时' }
const selected = ref('')
const sessions = computed(() => {
  const groups = new Map()
  for (const m of cabin.negotiations) {
    if (!groups.has(m.negotiation_id)) groups.set(m.negotiation_id, [])
    groups.get(m.negotiation_id).unshift(m)
  }
  return [...groups.values()].slice(0, 20)
})
const history = computed(() => sessions.value.map(group => ({
  ...group[0], status:terminal(group)?.type || group.find(m => m.type === 'RETRY')?.type
})))
const rows = computed(() => sessions.value.find(r => r[0].negotiation_id === selected.value) || sessions.value[0] || [])
const first = computed(() => rows.value[0])
const rounds = computed(() => roundsFor(sessions.value, first.value))
const currentRound = computed(() => rounds.value.find(r => r.id === first.value?.negotiation_id))
const last = computed(() => terminal(rows.value) || rows.value.at(-1))
const decision = computed(() => cabin.decisions.find(d => d.plan_id === first.value?.plan_id &&
  d.device + '.' + d.action === first.value?.setting && d.stage && d.outcome !== 'merged'))
const time = ts => new Date(ts).toLocaleTimeString('zh-CN', { hour12: false })
const phases = ['各方提案', '可接受范围', '候选与投票', '仲裁与执行']
const phaseOf = m => ({ PROPOSE: 0, CFP: 1, COUNTER_PROPOSE: 1, CANDIDATE: 2,
  ACCEPT: 2, REJECT: 2, INFORM: 2 }[m.type] ?? 3)
const finished = computed(() => rounds.value.at(-1)?.end)
const waiting = ref(false)
const warning = ref('')
const replayStep = ref(null)
const playing = computed(() => replayStep.value != null)
const step = computed(() => replayStep.value ?? (last.value ? phaseOf(last.value) : 0))
const visible = computed(() => rows.value.filter(m => phaseOf(m) <= step.value))
const constraint = computed(() => driverCheck(visible.value))
const proposals = computed(() => visible.value.filter(m => m.type === 'PROPOSE'))
// 仲裁器按优先级和请求时间降序发布提案，回退时使用第一项。
const baseline = computed(() => proposals.value[0]?.value)
const offer = computed(() => visible.value.find(m => m.type === 'CANDIDATE'))
const candidate = computed(() => offer.value?.value)
const comparison = computed(() => offer.value?.comparison)
const policies = { normal: '常规情境，使用固定权重', absent: '重点方未提案，使用固定权重',
  protected: '动态方案偏差更大，改用固定权重', dynamic: '动态方案未增大重点方偏差，采用动态权重' }
const lighting = computed(() => first.value?.setting === 'cabin_light.brightness')
const fmt = v => formatSetting(first.value?.setting, v)
const participants = computed(() => proposals.value.map(m => {
  const sender = m.sender === 'hmi' ? 'passenger' : m.sender
  const replies = visible.value.filter(r => r.sender === sender)
  const all = replies.find(r => r.type === 'COUNTER_PROPOSE')?.bounds || {}
  const bounds = m.request_id ? (all[m.request_id] ? [all[m.request_id]] : []) : Object.values(all)
  const vote = replies.find(r => ['ACCEPT', 'REJECT'].includes(r.type))
  return { ...m, bounds, vote: vote?.type }
}))
const senders = computed(() => [...new Map(participants.value.map(p => [p.sender, p])).values()])
const limits = computed(() => {
  const pairs = participants.value.flatMap(p => p.bounds)
  if (!pairs.length || participants.value.some(p => !p.bounds.length)
      || !pairs.every(pair => pair.every(Number.isFinite))) return null
  return [Math.max(...pairs.map(p => p[0])), Math.min(...pairs.map(p => p[1]))]
})
const common = computed(() => {
  if (!limits.value) return ''
  const [lo,hi] = limits.value
  return lo > hi ? '无共同范围' : lo === hi ? fmt(lo) : fmt(lo) + ' – ' + fmt(hi)
})
const domain = computed(() => ({
  'cabin_light.brightness':[0,100], 'hvac.fan':[0,7],
  'hvac.set_temp':[16,30], 'hvac.set_temp_passenger':[16,30]
})[first.value?.setting])
const position = v => 100 * (v-domain.value[0]) / (domain.value[1]-domain.value[0])
const intervalStyle = ([a,b]) => ({left:position(a)+'%', width:(position(b)-position(a))+'%'})
const result = computed(() => step.value === 3 ? terminal(rows.value) : null)
const confirmed = computed(() => result.value && result.value.type !== 'CANCEL' &&
  ['executed','unchanged'].includes(decision.value?.outcome))
const strategies = computed(() => [
  ['固定优先级', baseline.value], ['固定权重', comparison.value?.fixed],
  ['动态权重', comparison.value?.dynamic], ['最终仲裁', result.value?.value]
])
const fallback = computed(() => result.value?.fallback_reason ||
  visible.value.find(m => m.type === 'INFORM' && m.detail !== '全部参与方确认')?.detail || '旧记录未提供回退原因')
const summary = computed(() => {
  if (step.value === 3 && currentRound.value?.retry)
    return currentRound.value.rejected?.detail || currentRound.value.retry.detail
  if (result.value) {
    if (result.value.type === 'CANCEL') return '协商取消 · ' + result.value.detail
    if (result.value.type === 'FALLBACK') return fallback.value + ' · 按固定优先级回退至 ' + fmt(result.value.value)
    const delta = result.value.value - baseline.value
    if (lighting.value && Number.isFinite(delta) && delta !== 0)
      return '比固定优先级' + (delta < 0 ? '降低 ' : '提高 ') + Math.abs(delta) + ' 个百分点'
    return result.value.detail
  }
  if (step.value === 2) return candidate.value == null ? '等待候选值' : '候选值 ' + fmt(candidate.value) + ' · 核对各方投票'
  if (step.value === 1) return common.value ? '共同可接受范围 · ' + common.value : '征询各方可接受范围'
  return new Set(proposals.value.map(p => p.value)).size > 1 ? '各方目标不同，需要协商' : '收集各方目标'
})
let timer
let previousIds
function stop() {
  clearTimeout(timer)
  waiting.value = false
  replayStep.value = null
}
onUnmounted(stop)
function choose(id) {
  stop()
  warning.value = ''
  selected.value = id
}
function replay() {
  const ids = rounds.value.map(r => r.id)
  choose(ids[0])
  let index = 0
  function advance(i) {
    replayStep.value = i < 3 ? i : null
    if (i < 3) timer = setTimeout(() => advance(i + 1), ids.length > 1 ? 850 : 1600)
    else if (index + 1 < ids.length) {
      replayStep.value = 3
      timer = setTimeout(() => {
        selected.value = ids[++index]
        advance(0)
      }, 1400)
    }
  }
  advance(0)
}
function demo() {
  thermal.value = false
  choose('')
  previousIds = new Set(cabin.negotiations.map(m => m.negotiation_id))
  waiting.value = true
  runScenario(scenario.value.id, adjustable.value ? lightTarget.value : undefined)
  timer = setTimeout(() => {
    waiting.value = false
    warning.value = '未收到对应的协商记录，请检查智能体连接和仿真驾驶状态。'
  }, 6500)
}
watch(sessions, groups => {
  if (!waiting.value) return
  const session = groups.find(group => {
    const m = group[0]
    const setting = scenario.value.id === 'neg_air' ? 'hvac.fan' : 'cabin_light.brightness'
    return !previousIds.has(m.negotiation_id) && m.setting === setting
      && group.some(r => r.type === 'PROPOSE' && r.sender === 'passenger')
      && terminal(group)
  })
  if (session) {
    selected.value = session[0].negotiation_id
    replay()
  }
})
</script>

<template>
  <div class="workspace">
    <div class="panel online">
      <strong :title="agents.filter(online).map(a=>AGENT_LABEL[a]).join(' · ')"><i :class="online('coordinator')?'ok':'warn'">●</i> 智能体 {{ agents.filter(online).length }}/5</strong>
      <div class="switch" aria-label="选择待运行场景">
        <button v-for="d in demos" :key="d.id" :aria-pressed="!thermal && scenario.id === d.id"
          :disabled="waiting" :title="d.info" @click="scenario=d; thermal=false; warning=''">{{ d.label }}</button>
      </div>
      <button class="btn" :disabled="waiting || !supported(retryDemo) || !online('simulator') || !online('coordinator')"
        :title="supported(retryDemo) ? retryDemo.info : '请重启仿真器'" @click="scenario=retryDemo; demo()">一键重协商</button>
      <button class="btn" :disabled="waiting || !supported(fallbackDemo) || !online('simulator') || !online('coordinator')"
        :title="fallbackDemo.info" @click="scenario=fallbackDemo; demo()">一键回退</button>
      <button class="btn" :aria-pressed="thermal" @click="thermal = !thermal">{{ thermal ? '返回协商' : '温度对照' }}</button>
      <button class="btn run" :disabled="!supported(scenario) || !online('simulator') || !online('coordinator') || waiting" @click="demo">{{ waiting ? '场景启动中…' : !supported(scenario) ? '需重启后端' : '运行协商演示' }}</button>
    </div>
    <section v-if="thermal" class="panel thermal">
      <h2>双区温度 · 即时观测</h2>
      <div class="zones">
        <div v-for="z in zones" :key="z.label">
          {{ z.label }}实测 <strong class="accent">{{ degrees(z.v) }}</strong> {{ z.status }}
          <p class="muted">空调设定 {{ degrees(z.set) }}　学习偏好 {{ degrees(z.pref) }}</p>
        </div>
      </div>
      <h2>AutoTherm 车辆测试集 · 选择观察区间</h2>
      <div class="band"><span>实测温度</span><span>窗口覆盖率</span><span>区间内热感觉中性占比</span></div>
      <button v-for="b in bands" :key="b.low" class="band" :aria-pressed="band.low === b.low" @click="band = b">
        <span>{{ degrees(b.low) }} – {{ degrees(b.high) }}</span>
        <span>{{ percent(b.coverage) }}</span>
        <span>{{ percent(b.neutral_given_inside) }}</span>
      </button>
      <p class="muted">离线统计来自 4 人的 238 个 30 秒窗口，按人等权，中性指热感觉评分为 0。</p>
      <p>切换区间只对照当前读数，不判断个人舒适度，也不会调整空调。</p>
    </section>
    <template v-else>
    <div class="panel metrics">
      <small>最近 {{ sessions.length }} 轮<br>仅统计已仲裁项</small>
      <div v-for="[label,value,n] in stats" :key="label"
        :class="{warn: ['优先级回退','提案违反驾驶员约束','仲裁后违反驾驶员约束'].includes(label) && parseInt(n) > 0}">
        <span>{{ label }}</span><strong>{{ value }}</strong><small>{{ n }}</small>
      </div>
    </div>
    <section class="panel history">
      <h2>演示场景 · {{ scenario.label }}</h2>
      <p class="brief">{{ supported(scenario) ? scenario.info : '当前仿真器未加载此场景，请重启后端。' }}</p>
      <div v-if="adjustable" class="target">
        <label>下次演示 · 驾驶员目标
          <select v-if="cabin.sim?.light_targets?.length" v-model="lightTarget" :disabled="waiting">
            <option v-for="v in cabin.sim.light_targets" :key="v" :value="v">{{ v }}%{{ v === 80 ? ' · 原始对照' : '' }}</option>
          </select>
          <small v-else>请连接新版仿真器以调参</small>
        </label>
        <small>仅为仿真设定，未做实车标定。切换后点击运行。</small>
      </div>
      <h2>最近协商</h2>
      <button v-for="m in history" :key="m.negotiation_id" :class="{ chosen: first?.negotiation_id === m.negotiation_id }"
        @click="choose(m.negotiation_id)">
        {{ SETTING_LABEL[m.setting] }}{{ m.attempt > 1 ? " · 第 " + m.attempt + " 轮" : "" }}
        <small>{{ scenes[m.scene] }} · <span :class="m.status==='FALLBACK'?'warn':'muted'">{{ labels[m.status] || '进行中' }}</span><br>{{ time(m.ts) }}</small>
      </button>
      <span v-if="!first" class="muted">等待多方提案</span>
    </section>
    <section class="panel messages">
      <div v-if="waiting || warning || !first" class="intro" role="status">
        <div class="preview"><span>提案</span><b>→</b><span>协商中心</span><b>→</b><span>仲裁器</span></div>
        <strong>{{ warning || scenario.info }}</strong>
        <p class="muted">{{ cabin.driverCameraActive ? '摄像头正在接管驾驶状态，请关闭驾驶员监测摄像头后重试。' :
          '演示约 2 秒后触发冲突，随后分步回放真实协商记录。' }}</p>
        <button v-if="warning && first" class="btn" @click="warning = ''">查看最近记录</button>
      </div>
      <template v-else>
        <div class="heading">
          <strong>{{ SETTING_LABEL[first.setting] }} · {{ playing ? '分步回放' : '协商记录' }}</strong>
          <button v-if="finished" class="btn" @click="playing ? choose(rounds.at(-1).id) : replay()">
            {{ playing ? '跳到结果' : rounds.length > 1 ? '回放全程' : '回放本次' }}
          </button>
        </div>
        <nav v-if="rounds.length > 1" class="rounds" aria-label="重协商流程">
          <template v-for="(r,i) in rounds" :key="r.id">
            <span v-if="i" aria-hidden="true">→</span>
            <button :aria-pressed="r.id === first.negotiation_id" @click="choose(r.id)">
              <b>第 {{ r.attempt }} 轮 {{ r.candidate == null ? '' : '· ' + fmt(r.candidate) }}</b>
              <small v-if="r.end" :class="r.end.type === 'SUBMIT' ? 'ok' : 'warn'">{{ labels[r.end.type] }} {{ fmt(r.end.value) }}</small>
              <small v-else-if="r.rejected" class="warn">{{ AGENT_LABEL[r.rejected.sender] || r.rejected.sender }}拒绝</small>
              <small v-else>{{ r.retry ? '无交集，继续让步' : '征询中' }}</small>
            </button>
          </template>
        </nav>
        <div class="steps">
          <span v-for="(name,i) in phases" :key="name" :class="{active:step >= i}">{{ i+1 }} {{ name }}</span>
        </div>
        <div class="flow">
          <div class="sources">
            <div v-for="p in senders" :key="p.sender" :class="p.vote==='REJECT'?'warn':p.vote?'ok':''">
              {{ AGENT_LABEL[p.sender] || p.sender }} · {{ labels[p.vote] || (p.bounds.length ? '已回应' : '提案') }}
            </div>
          </div>
          <b class="arrow">→</b>
          <div class="node" :class="{lit:step>=1,warn:limits && limits[0]>limits[1]}">协商中心<strong>{{ candidate == null ? (step ? common || '征询中' : '待征询') : fmt(candidate) }}</strong></div>
          <b class="arrow" :class="{lit:result}">→</b>
          <div class="node" :class="{lit:result}">仲裁器<strong :class="{warn:result?.type==='FALLBACK'}">{{ result ? labels[result.type] + ' ' + fmt(result.value) : currentRound?.retry && step === 3 ? '重新征询' : '待仲裁' }}</strong></div>
        </div>
        <div class="summary" :class="{warn:result?.type==='FALLBACK'}" aria-live="polite">{{ summary }}</div>
        <div v-if="constraint" class="constraint">
          <b>驾驶员约束</b>
          <span>{{ constraint.lo > constraint.hi ? '多项约束无交集' : fmt(constraint.lo) + ' – ' + fmt(constraint.hi) }}</span>
          <span v-for="m in constraint.conflicts" :key="m.request_id" class="warn">
            {{ AGENT_LABEL[m.sender] || m.sender }} {{ fmt(m.value) }} 越界
          </span>
          <span v-if="constraint.violation !== null" :class="constraint.violation ? 'warn' : 'ok'">
            仲裁 {{ fmt(result.value) }} {{ constraint.violation ? '违反约束' : '符合约束' }}
          </span>
        </div>
        <div v-for="(p,i) in participants" :key="i" class="offer">
          <div class="line">
            <b>{{ AGENT_LABEL[p.sender] || p.sender }}</b>
            <strong>{{ fmt(p.value) }}</strong>
            <small v-if="p.bounds.length">可接受 {{ p.bounds.map(pair => pair[0] === pair[1] ? '仅 ' + fmt(pair[0]) : pair.map(fmt).join(' – ')).join(' / ') }}</small>
            <b v-if="p.vote" :class="p.vote === 'ACCEPT' ? 'ok' : 'warn'">{{ labels[p.vote] }}</b>
          </div>
          <div v-if="domain" class="track">
            <div v-for="(pair,j) in p.bounds" :key="j" class="range" :style="intervalStyle(pair)"></div>
            <em :style="{left:position(p.value)+'%'}"></em>
            <i v-if="candidate != null" :style="{left:position(candidate)+'%'}"></i>
          </div>
          <small v-if="step === 0">{{ p.detail }}</small>
        </div>
        <div v-if="domain && limits" class="joint" :class="{warn:limits[0]>limits[1]}">
          <b>共同可行域 · {{ common }}</b>
          <div class="track">
            <div v-if="limits[0]<=limits[1]" class="range" :style="intervalStyle(limits)"></div>
            <i v-if="candidate != null" :style="{left:position(candidate)+'%'}"></i>
          </div>
        </div>
        <small v-if="domain" class="legend">{{ fmt(domain[0]) }} — {{ fmt(domain[1]) }}　<span class="accent">● 理想值</span>　<span class="ok">▬ 可接受范围</span>　│ 候选值</small>
        <details :key="first.negotiation_id">
          <summary>逐轮消息（{{ visible.length }}）</summary>
          <article v-for="(m,i) in visible" :key="i">
            <small>阶段 {{ m.round }}</small>
            <b>{{ AGENT_LABEL[m.sender] || m.sender }}</b>
            <span :class="['REJECT','CANCEL','FALLBACK'].includes(m.type) ? 'warn' : 'accent'">{{ labels[m.type] }}</span>
            <div>{{ m.detail }}
              <strong v-if="m.value != null"> · {{ fmt(m.value) }}</strong>
              <span v-for="(pair,id) in m.bounds" :key="id"> · {{ pair.map(fmt).join(' – ') }}</span>
            </div>
          </article>
        </details>
      </template>
    </section>
    <aside class="panel">
      <h2>方案对比</h2>
      <p v-if="waiting || warning || !first" class="muted">等待本次演示</p>
      <template v-else>
        <div v-for="([label,v],i) in strategies" :key="label" class="strategy" :class="{accent:i===3}">
          <span :title="i === 0 ? '采用优先级最高的原始提案' : label">{{ label }}</span>
          <progress v-if="domain && v!=null" :value="position(v)" max="100"></progress><span v-else></span>
          <strong>{{ fmt(v) }}</strong>
        </div>
        <small v-if="lighting && proposals[0]?.sender === 'driver_monitor'" class="origin">
          固定优先级取驾驶员原始提案 {{ fmt(baseline) }}（仿真目标）
        </small>
        <div v-if="result" class="receipt" :class="confirmed ? 'ok' : 'warn'">
          {{ result.type === 'CANCEL' ? '已取消' : outcomes[decision?.outcome] || '暂无设备确认' }}
          <strong v-if="confirmed && decision.value != null">{{ fmt(decision.value) }}</strong>
          <small v-if="result.elapsed_ms != null"> · {{ result.elapsed_ms }} ms</small>
        </div>
        <p v-else class="muted">{{ playing ? '回放中 · 不重复下发指令' : currentRound?.retry ? '本轮未执行，已重新征询' : '等待仲裁' }}</p>
        <hr>
      <h2>决策情境 · {{ scenes[first?.scene] || '等待提案' }}</h2>
      <div v-if="comparison" class="policy">
        <div v-if="comparison.fixed_error != null" class="muted">
          {{ ['驾驶员','乘客','环境'][comparison.role] }}目标偏差（固定 / 动态）
          {{ +comparison.fixed_error.toFixed(2) }} / {{ +comparison.dynamic_error.toFixed(2) }}
        </div>
        <div class="accent">{{ comparison.fixed === comparison.dynamic && comparison.policy === 'dynamic' ? '两种权重得出相同候选值' : policies[comparison.policy] }}</div>
      </div>
      <p v-if="result && candidate == null" class="muted">{{ limits && limits[0] > limits[1] ? '各方范围无交集，未进入加权计算。' : '没有可供对照的协商候选值。' }}</p>
      <template v-else>
      <div v-for="(w,i) in comparison?.weights || first?.weights" :key="i" class="weight">
        {{ ['驾驶员','乘客','环境','偏好'][i] }}
        <progress :value="w" max="1"></progress>{{ Math.round(w*100) }}%
      </div>
      </template>
        <small>方案 {{ first.plan_id }}</small>
      </template>
    </aside>
    </template>
  </div>
</template>

<style scoped>
.rounds {display:flex; gap:6px; align-items:center; margin:12px 0; color:var(--muted)}
.rounds button {flex:1; min-width:0; padding:8px 2px; background:none; color:var(--text); border:1px solid var(--line-strong); border-radius:7px; font-size:13px; font-variant-numeric:tabular-nums}
.rounds small {display:block; margin-top:4px; font-size:12px}
.rounds button:hover,.rounds button[aria-pressed=true] {background:var(--panel-2); border-color:var(--accent); color:var(--accent)}
.workspace { display:grid; height:100%; gap:12px; grid-template-columns: 18% minmax(0,1fr) 26%; grid-template-rows:auto auto minmax(0,1fr); font-size:14px }
.online { display:flex; align-items:center; gap:16px; flex-wrap:wrap; grid-column:1/-1 }
.online,.metrics { padding:8px 14px; gap:10px }
.switch { display:flex; background:var(--bg-1); border-radius:11px; padding:3px; margin-right:auto }
.switch button { background:none; color:var(--muted); border:none; padding:7px 14px; border-radius:9px }
.switch button[aria-pressed=true],.switch button:hover { background:var(--panel-2); color:var(--accent) }
.online .run { background:var(--accent); color:var(--bg-0); font-weight:700 }
.online .run:disabled { opacity:.55 }
.metrics { grid-column:1/-1; display:grid; grid-template-columns: auto 1fr 1fr 1.35fr 1.45fr 1.15fr; align-items:center }
.metrics div { display:flex; gap:7px; align-items:baseline; border-left:1px solid var(--line); padding-left:12px; flex-wrap:wrap; font-size:13px }
.constraint { display:flex; align-items:baseline; flex-wrap:wrap; gap:6px 12px; padding:9px 0; border-block:1px solid var(--line); font-size:13px; font-variant-numeric:tabular-nums }
.metrics strong { font-size:19px; font-variant-numeric:tabular-nums }
.flow,.preview { display:grid; grid-template-columns:1.25fr 8% 1fr 8% 1fr; align-items:center; text-align:center; font-size:13px }
.preview { width:95%; margin-bottom:24px; color:var(--accent) }
.node,.sources div,.preview span { background:var(--bg-1); border:1px solid var(--line-strong); border-radius:9px; padding:6px }
.node strong { display:block; margin-top:3px }
.sources { display:grid; gap:3px }
.sources div { padding:3px }
.arrow { font-size:24px; color:var(--muted) }
.lit,.sources div.ok { border-color:currentColor }
.lit,.sources+.arrow { color:var(--accent) }
.joint { color:var(--ok); padding:6px 0 1px }
.strategy { display:grid; grid-template-columns:6em 1fr 56px; align-items:center; margin:11px 0; gap:5px }
.strategy strong { text-align:right; font-size:16px; white-space:nowrap }
.strategy progress { accent-color:var(--muted) }
.strategy.accent progress { accent-color:var(--accent) }
.receipt { background:var(--bg-1); padding:9px; border-radius:8px; text-align:center }
.receipt strong { padding-left:8px; font-size:17px }
.workspace .warn { color:var(--warn) }

.policy { line-height:1.65; font-size:13px }
.thermal { grid-column:1/-1; grid-row:2/4; padding:20px; line-height:1.5 }
.zones { display:grid; grid-template-columns:1fr 1fr; gap:16px; margin-bottom:16px }
.zones>div { background:var(--panel-2); padding:12px 16px; border-radius:12px }
.zones strong { font-size:24px; margin:0 12px }
.thermal p { margin:6px 0 }
.band { display:grid; grid-template-columns:repeat(3,1fr); width:100%; text-align:left; padding:9px 14px; color:inherit; background:transparent; border:1px solid transparent; border-radius:8px }
button.band:hover { background:var(--panel-2) }
button.band[aria-pressed=true] { color:var(--accent); border-color:currentColor; background:var(--panel-2) }
section,aside { overflow:auto; scrollbar-width:thin; scrollbar-color:var(--line-strong) transparent }
.target { font-size:13px; margin-bottom:14px }
.target small,.origin { display:block; line-height:1.5; margin:0 0 8px }
.target select { width:100%; background:var(--bg-1); color:var(--accent); padding:6px; border:1px solid var(--line-strong); border-radius:6px; margin:6px 0 }
.brief { margin:0 0 14px; padding-bottom:12px; border-bottom:1px solid var(--line); line-height:1.55 }
.history button { background:transparent; border:1px solid transparent; border-radius:10px; text-align:left; width:100%; padding:10px }
.history button.chosen { background:var(--panel-2); border-color:var(--line-strong); color:var(--accent) }
small { color:var(--muted); font-size:12px }
.history small { display:block; margin-top:5px }
article { padding:10px 0; border-top:1px solid var(--line); line-height:1.6 }
article b { margin:0 12px }
article div { color:var(--muted); overflow-wrap:anywhere }
article strong,.accent,.value { color:var(--accent) }
.weight { display:grid; grid-template-columns:48px 1fr 40px; gap:8px; align-items:center; margin:9px 0 }
progress { width:100%; height:9px; accent-color:var(--accent) }
hr { margin:12px 0; border:0; border-top:1px solid var(--line) }
.intro { display:grid; align-content:center; justify-items:center; min-height:260px; text-align:center }
.intro strong,.summary { font-size:15px }
.heading,.line { display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap }
.heading { min-height:34px; font-size:16px }
.heading button { font-size:13px }
.steps { display:grid; grid-template-columns:repeat(4,1fr); gap:6px; margin:9px 0 }
.steps span { border-bottom:3px solid var(--line); color:var(--muted); padding-bottom:8px; font-size:13px }
.steps .active { border-color:var(--accent); color:var(--text) }
.summary { color:var(--accent); font-weight:600; margin:12px 0 }
.offer { padding:6px 0; border-top:1px solid var(--line) }
.line { justify-content:flex-start; font-variant-numeric:tabular-nums }
.line b:first-child { min-width:74px }
.line strong { min-width:52px; color:var(--accent) }
.line b:last-child { margin-left:auto }
.track { position:relative; background:var(--bg-1); height:10px; margin:9px 0 4px; border-radius:4px }
.track em { position:absolute; top:50%; transform:translate(-50%,-50%); width:11px; height:11px; border-radius:50%; background:var(--accent); box-shadow:0 0 0 2px var(--bg-0) }
.range,.track i { position:absolute; top:-3px; bottom:-3px }
.range { min-width:3px; border:2px solid var(--ok); border-radius:4px; background:#34d39944 }
.track i { background:white; width:2px }
.legend { display:block; margin:6px 0 12px }
summary { cursor:pointer; color:var(--muted); padding:8px 0 }
aside { overflow-wrap:anywhere }
@media(prefers-reduced-motion:no-preference){
  .range,.track i,.summary,.node.lit,.sources div { animation: reveal .35s ease-out }
  @keyframes reveal { from { opacity:0; transform:translateY(4px) } }
}
@media(max-height:800px) {
  .workspace { gap:7px }
  .workspace section,.workspace aside { padding:9px 12px }
  .steps { margin:6px 0 }
  .summary { margin:7px 0 }
  .offer { padding:3px 0 }
  .weight { margin:6px 0 }
  .track { height:7px; margin:7px 5px 5px }
}
@media(max-width:1000px){.workspace{display:flex;flex-direction:column;height:auto}section{max-height:420px}.online{gap:8px}}
@media(max-width:760px){
  .metrics,.zones { grid-template-columns:1fr 1fr }
  .metrics>small,.metrics>div:last-child { grid-column:1/-1 }
  .switch { order:4; width:100% }
  .switch button { flex:1; padding:6px 2px }
  .flow { font-size:11px }
  .history { max-height:140px }
}
</style>

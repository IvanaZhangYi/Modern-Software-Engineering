<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { askAssistant, cabin, cancelAssistant, transcribe } from '../cabin'
import { AGENT_LABEL, PRIORITY_LABEL, SETTING_LABEL, formatSetting } from '../labels'
import Icon from '../components/Icon.vue'
import RecommendCards from '../components/RecommendCards.vue'

const text = ref('')
const seat = ref('front_passenger')
const QUICK = ['有点闷，想安静一会儿', '把空调调到22度再开外循环', '今天好累，放松一下', '主驾有点热，副驾不用动', '把灯打开']

function send(t = text.value) {
  if (!t.trim()) return
  askAssistant(t.trim(), seat.value)
  text.value = ''
}

const sessions = computed(() => cabin.agentSessions)
const busy = computed(() => sessions.value.length > 0 && !sessions.value.at(-1).done)
const chat = ref(null)
watch(() => sessions.value.map((s) => s.events.length + (s.done ? 1 : 0)).join(), async () => {
  await nextTick()
  chat.value?.scrollTo({ top: chat.value.scrollHeight, behavior: 'smooth' })
})

// 工具调用 + 观察结果合成一行
const OUTCOME = {
  merged: ['联合执行已确认', 'ok'], executed: ['已执行', 'ok'], failed: ['执行失败', 'danger'], unchanged: ['无变化', 'muted'], rejected: ['被拒绝', 'danger'],
  needs_confirmation: ['需乘客确认', 'warn'], recommended: ['已发推荐卡片', 'info'],
  invalid: ['参数不合法', 'muted'], skipped: ['已跳过', 'muted'], timeout: ['等待超时', 'warn'],
}
const settingText = (a) => {
  const key = `${a.device}.${a.action}`
  return `${SETTING_LABEL[key] || key} → ${formatSetting(key, a.value)}`
}
function describe(ev) {
  const o = ev.observation || {}
  if (ev.tool === 'get_cabin_state') {
    const d = o.device || {}
    return { tone: 'info', label: '读取状态',
             text: `主驾 ${d['hvac.set_temp']}℃ · 副驾 ${d['hvac.set_temp_passenger']}℃ · 风量 ${d['hvac.fan']} 档 · ${d['hvac.air_mode'] === 'fresh' ? '外循环' : '内循环'}` }
  }
  if (ev.tool === 'recommend') {
    return { tone: 'info', label: OUTCOME[o.outcome]?.[0] || o.outcome, text: (ev.args.actions || []).map(settingText).join('、') }
  }
  const [label, tone] = OUTCOME[o.outcome] || [o.outcome, 'muted']
  let note = o.note || ''
  if (o.blocked_by) {
    note = `被${AGENT_LABEL[o.blocked_by.source] || o.blocked_by.source}（${PRIORITY_LABEL[o.blocked_by.priority]}）占用${note.match(/，剩余.*/)?.[0] || ''}`
  }
  return { tone, label, text: settingText({ ...ev.args, value: o.value ?? ev.args.value }), note }
}
const evName = { fallback: '切换本地规则', timeout: '超时', max_rounds: '达到最大轮数', cancelled: '已取消' }

// 按住说话：转写后直接向智能助手提问
const recording = ref(false)
const asr = ref({ state: 'idle', text: '', ms: null, error: '' })
let recorder, chunks = []
async function startTalk() {
  asr.value = { state: 'idle', text: '', ms: null, error: '' }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    chunks = []
    recorder = new MediaRecorder(stream)
    recorder.ondataavailable = (e) => e.data.size && chunks.push(e.data)
    recorder.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop())
      const blob = new Blob(chunks, { type: recorder.mimeType })
      if (blob.size < 1000) return
      asr.value.state = 'busy'
      try {
        const r = await transcribe(blob, 'int8', false)
        asr.value = { state: 'done', text: r.text, ms: r.infer_ms, error: r.text ? '' : '没有识别到语音' }
        if (r.text) send(r.text)
      } catch (e) {
        asr.value = { state: 'error', text: '', ms: null, error: `语音转写失败：${e.message}` }
      }
    }
    recorder.start()
    recording.value = true
  } catch (e) {
    asr.value = { state: 'error', text: '', ms: null, error: `无法使用麦克风：${e.message}` }
  }
}
function stopTalk() {
  if (recorder && recording.value) recorder.stop()
  recording.value = false
}
const sourceText = (s) => s?.source === 'cloud' ? `云端 · ${s.model}` : '本地规则'
</script>

<template>
  <div class="assistant">
    <div class="panel chatbox">
      <h2>
        <i class="dot on" />智能助手
        <span class="muted small">ReAct 多轮工具调用 · 每一步都经过仲裁器</span>
        <button v-if="busy" class="btn stopbtn" @click="cancelAssistant"><Icon name="stop" :size="14" /> 取消</button>
      </h2>
      <div ref="chat" class="chat scroll">
        <div v-if="!sessions.length" class="empty muted">
          试试右侧的快捷提问。助手会先读取座舱状态，再调用工具请求操作；被仲裁器拒绝或需要乘客确认时，会根据观察结果调整做法。
        </div>
        <div v-for="s in sessions" :key="s.session_id" class="session">
          <div class="user"><span class="bubble">{{ s.text }}</span></div>
          <div class="steps">
            <template v-for="(ev, i) in s.events" :key="i">
              <div v-if="ev.type === 'observation'" class="step" :class="describe(ev).tone">
                <span class="round">第 {{ ev.round }} 轮</span>
                <code>{{ ev.tool }}</code>
                <span class="label">{{ describe(ev).label }}</span>
                <span class="txt">{{ describe(ev).text }}</span>
                <span v-if="describe(ev).note" class="note">{{ describe(ev).note }}</span>
              </div>
              <div v-else-if="evName[ev.type]" class="step warn">
                <span class="label">{{ evName[ev.type] }}</span><span class="txt">{{ ev.note }}</span>
              </div>
            </template>
          </div>
          <div class="ai">
            <span class="avatar">AI</span>
            <div class="bubble">
              {{ s.reply || '正在调用工具…' }}
              <div class="muted small">{{ sourceText(s) }}<template v-if="s.elapsed_ms != null"> · {{ s.elapsed_ms }} ms</template></div>
            </div>
          </div>
        </div>
      </div>
      <form class="input" @submit.prevent="send()">
        <select v-model="seat" title="说话人座位">
          <option value="front_passenger">副驾</option>
          <option value="driver">主驾</option>
        </select>
        <input v-model="text" placeholder="输入指令或问题，例如：有点闷，想安静一会儿" />
        <button class="btn primary" type="submit"><Icon name="send" :size="16" /></button>
      </form>
    </div>

    <div class="side">
      <div class="panel talk">
        <button class="mic" :class="{ on: recording }" @pointerdown.prevent="startTalk" @pointerup="stopTalk"
                @pointerleave="stopTalk">
          <Icon name="mic" :size="30" />
        </button>
        <div class="tip">{{ recording ? '松开结束' : '按住说话' }}</div>
        <div class="asr small">
          <template v-if="asr.state === 'busy'">正在转写…</template>
          <template v-else-if="asr.text">「{{ asr.text }}」<span class="muted"> · {{ asr.ms }} ms</span></template>
          <span v-else-if="asr.error" class="warn">{{ asr.error }}</span>
          <span v-else class="muted">语音由边缘推理服务 faster-whisper 转写</span>
        </div>
      </div>
      <div v-if="cabin.recommendations.length || cabin.notices.length" class="panel recs">
        <h2>待确认 <span class="badge warn">{{ cabin.recommendations.length + cabin.notices.length }}</span></h2>
        <div class="scroll fill"><RecommendCards inline /></div>
      </div>
      <div class="panel quick">
        <h2>快捷提问</h2>
        <button v-for="q in QUICK" :key="q" class="btn" :disabled="busy" @click="send(q)">{{ q }}</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.assistant { height: 100%; display: grid; grid-template-columns: 1fr 300px; gap: 12px; min-height: 0; }
.chatbox { display: flex; flex-direction: column; min-height: 0; }
.stopbtn { margin-left: auto; font-size: 12px; padding: 2px 10px; display: inline-flex; gap: 4px; align-items: center; }
.chat { flex: 1; min-height: 0; display: flex; flex-direction: column; gap: 14px; padding-right: 4px; }
.empty { margin: auto; max-width: 420px; text-align: center; line-height: 1.7; font-size: 13px; }
.session { display: flex; flex-direction: column; gap: 6px; }
.user { display: flex; justify-content: flex-end; }
.user .bubble { background: linear-gradient(135deg, var(--accent), var(--accent-2)); color: #fff; }
.bubble { padding: 8px 12px; border-radius: 14px; max-width: 80%; font-size: 14px; line-height: 1.5; }
.steps { display: flex; flex-direction: column; gap: 4px; margin-left: 38px; }
.step {
  display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: baseline; font-size: 12px; padding: 5px 10px; border-radius: 10px;
  border: 1px solid var(--line); border-left-width: 3px; background: rgba(10, 22, 46, 0.5);
}
.step.ok { border-left-color: var(--ok); }
.step.danger { border-left-color: var(--danger); }
.step.warn { border-left-color: var(--warn); }
.step.info { border-left-color: var(--accent); }
.step.muted { border-left-color: var(--muted); }
.round { color: var(--muted); }
code { color: #9fd3ff; font-size: 11px; }
.step .label { font-weight: 700; }
.step.ok .label { color: var(--ok); } .step.danger .label { color: var(--danger); }
.step.warn .label { color: var(--warn); } .step.info .label { color: var(--accent); }
.note { flex-basis: 100%; color: var(--warn); }
.ai { display: flex; gap: 8px; align-items: flex-start; }
.avatar {
  width: 30px; height: 30px; border-radius: 50%; display: grid; place-items: center; font-size: 11px; font-weight: 700;
  background: rgba(56, 182, 255, 0.2); border: 1px solid rgba(56, 182, 255, 0.5); flex: none;
}
.ai .bubble { background: var(--panel-2); border: 1px solid var(--line); }
.input { display: flex; gap: 8px; margin-top: 10px; }
.input input, .input select {
  background: rgba(8, 18, 40, 0.6); border: 1px solid var(--line); border-radius: 12px; color: var(--text); font: inherit; padding: 8px 12px;
}
.input input { flex: 1; min-width: 0; }
.input .btn { display: grid; place-items: center; padding: 0 14px; }
.side { display: flex; flex-direction: column; gap: 12px; min-height: 0; }
.talk { display: flex; flex-direction: column; align-items: center; gap: 6px; text-align: center; flex: none; }
.recs { display: flex; flex-direction: column; min-height: 0; flex: 1.4; }
.fill { flex: 1; min-height: 0; }
.mic {
  width: 76px; height: 76px; border-radius: 50%; border: none; color: #fff; margin-top: 4px; user-select: none; touch-action: none;
  background: radial-gradient(circle at 35% 30%, #6fd0ff, var(--accent-2));
  box-shadow: 0 0 0 6px rgba(56, 182, 255, 0.15), 0 10px 30px rgba(47, 123, 255, 0.4);
  display: grid; place-items: center; transition: transform 0.1s;
}
.mic.on { background: radial-gradient(circle at 35% 30%, #ff9aa5, var(--danger)); transform: scale(1.06);
          box-shadow: 0 0 0 10px rgba(255, 93, 108, 0.2); }
.tip { font-weight: 600; }
.asr { min-height: 32px; }
.quick { display: flex; flex-direction: column; gap: 6px; flex: 1; min-height: 0; overflow: auto; }
.quick .btn { text-align: left; font-size: 13px; }
.quick .btn:disabled { opacity: 0.5; cursor: default; }
@media (max-width: 1000px) {
  .assistant { height: auto; grid-template-columns: 1fr; }
  .chatbox { min-height: 420px; }
}
</style>

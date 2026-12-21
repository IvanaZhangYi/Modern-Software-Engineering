// MQTT 连接和座舱状态：HMI 直接通过 WebSocket 订阅总线，不经过后端转发。
import mqtt from 'mqtt'
import { reactive } from 'vue'

const params = new URLSearchParams(location.search)
export const BROKER_URL =
  params.get('broker') || import.meta.env.VITE_MQTT_URL || `ws://${location.hostname || 'localhost'}:9001`

// 边缘推理服务（语音转写、表情识别），默认与页面同主机的 8000 端口
export const EDGE_URL =
  params.get('edge') || import.meta.env.VITE_EDGE_URL || `http://${location.hostname || 'localhost'}:8000`

export const cabin = reactive({
  connected: false,
  agents: {},          // name -> online
  sensors: {},         // name -> payload
  uncertain: [],
  device: {},          // 'hvac.set_temp' -> value
  holds: {},
  driver: { level: 'normal' },
  passenger: null,
  alert: { level: 'none' },
  negotiations: [],
  decisions: [],       // 最新在前
  sim: { scenario: '', narration: '', scenarios: [] },
  emotion: null,       // 最近一次表情识别结果
  emotionService: null, // 后端确认的主动服务模式、识别进度与冷却
  driverCameraActive: false,
  driverCameraCalibrating: false,
  recommendations: [], // 等待乘客确认的推荐卡片
  notices: [],         // 已自动执行的低风险操作（可撤销）
  preferences: {},
  agentSessions: [],   // 智能助手对话：[{session_id, text, seat, events: [...], reply, source, done}]，最新在后
  alerts: [],          // 驾驶员 / 安全提醒历史，最新在前
})

// 当前页面：home / cabin / assistant / safety / logs
export const ui = reactive({ page: 'home' })

const MAX_DECISIONS = 60
let client

export function connect() {
  client = mqtt.connect(BROKER_URL, { reconnectPeriod: 2000, clientId: `hmi-${Math.random().toString(16).slice(2, 8)}` })
  client.on('connect', () => {
    cabin.connected = true
    client.subscribe(['cabin/#'])
  })
  client.on('close', () => { cabin.connected = false })
  client.on('message', (topic, buf) => {
    let msg
    try { msg = JSON.parse(buf.toString()) } catch { return }
    route(topic, msg)
  })
}

function route(topic, msg) {
  const [, kind, sub, name] = topic.split('/')
  if (kind === 'sensor') cabin.sensors[sub] = msg
  else if (kind === 'agent' && sub === 'status') cabin.agents[name] = msg.online
  else if (topic === 'cabin/device/state') { cabin.device = msg.state; cabin.uncertain = msg.uncertain || []; cabin.holds = msg.holds || {} }
  else if (topic === 'cabin/state/driver') {
    if (cabin.driverCameraActive && msg.simulated) return
    if (msg.ts && cabin.driver.ts && msg.ts < cabin.driver.ts) return
    const prev = cabin.driver
    cabin.driver = msg
    if (msg.level !== prev.level || msg.fatigue_grade !== prev.fatigue_grade) {
      const tone = msg.fatigue_grade >= 3 || msg.level === 'asleep' ? 'danger'
        : msg.fatigue_grade >= 1 || msg.level === 'distracted' ? 'warn' : 'info'
      pushAlert('driver', tone,
        `驾驶员：${msg.fatigue_label || msg.level}${msg.level === 'distracted' ? '（注意力分散）' : ''}`)
    }
  }
  else if (topic === 'cabin/dms/status') {
    cabin.driverCameraActive = !!msg.active
    cabin.driverCameraCalibrating = !!msg.active && !!msg.calibrating
  }
  else if (topic === 'cabin/state/passenger') cabin.passenger = msg
  else if (topic === 'cabin/alert/safety') {
    if (msg.level !== cabin.alert.level) {
      pushAlert('safety', msg.level === 'critical' ? 'danger' : ['warning', 'fault'].includes(msg.level) ? 'warn' : 'info',
        `前向安全：${msg.message}${msg.ttc_s ? `（TTC ${msg.ttc_s} s）` : ''}`)
    }
    cabin.alert = msg
  }
  else if (topic === 'cabin/agent/trace') onTrace(msg)
  else if (topic === 'cabin/negotiation/trace') {
    cabin.negotiations.unshift(msg)
    if (cabin.negotiations.length > 300) cabin.negotiations.pop()
  }
  else if (topic === 'cabin/decision') {
    if (cabin.decisions.some(d => d.decision_id === msg.decision_id)) return
    cabin.decisions.unshift(msg)
    if (cabin.decisions.length > MAX_DECISIONS) cabin.decisions.length = MAX_DECISIONS
  } else if (topic === 'cabin/sim/status') cabin.sim = msg
  else if (topic === 'cabin/state/passenger_emotion') cabin.emotion = msg
  else if (topic === 'cabin/emotion_service/status') {
    cabin.emotionService = msg
    // 后端维护有效卡片列表，重置 / 过期后同步清理所有 HMI 的旧情绪卡片。
    if (Array.isArray(msg.recommendation_ids)) {
      cabin.recommendations = cabin.recommendations.filter(r => r.kind !== 'emotion' || msg.recommendation_ids.includes(r.recommendation_id))
    }
    if (Array.isArray(msg.notice_ids)) {
      cabin.notices = cabin.notices.filter(n => n.kind !== 'emotion' || msg.notice_ids.includes(n.notice_id))
    }
  }
  else if (topic === 'cabin/state/preference') cabin.preferences = msg.preferences || {}
  else if (topic === 'cabin/hmi/recommend') {
    cabin.recommendations.unshift({ ...msg, receivedAt: Date.now() })
    cabin.recommendations.length = Math.min(cabin.recommendations.length, 5)
  } else if (topic === 'cabin/hmi/notice') {
    cabin.notices.unshift({ ...msg, receivedAt: Date.now() })
    cabin.notices.length = Math.min(cabin.notices.length, 5)
  }
}

// 推荐过期（默认 60 秒）、提示过期（撤销时限）后自动移除
setInterval(() => {
  const now = Date.now()
  cabin.recommendations = cabin.recommendations.filter((r) => now - r.receivedAt < (r.expires_s || 60) * 1000)
  cabin.notices = cabin.notices.filter((n) => now - n.receivedAt < Math.min(n.undo_s || 30, 30) * 1000)
}, 1000)

function publish(topic, payload) {
  client?.publish(topic, JSON.stringify({ ...payload, ts: Date.now() }))
}

function pushAlert(kind, tone, text) {
  cabin.alerts.unshift({ kind, tone, text, ts: Date.now() })
  if (cabin.alerts.length > 40) cabin.alerts.length = 40
}

function onTrace(ev) {
  let s = cabin.agentSessions.find((x) => x.session_id === ev.session_id)
  if (!s) {
    s = { session_id: ev.session_id, text: ev.text || '', seat: ev.seat, events: [], reply: '', source: ev.source,
          model: ev.model, done: false }
    cabin.agentSessions.push(s)
    if (cabin.agentSessions.length > 12) cabin.agentSessions.shift()
  }
  s.source = ev.source
  s.model = ev.model
  if (ev.type === 'user') s.text = ev.text
  else if (ev.type === 'final') { s.reply = ev.text; s.done = true; s.elapsed_ms = ev.elapsed_ms }
  else s.events.push(ev)
}

export const runScenario = (scenario, light_target) => publish('cabin/sim/control', { scenario, light_target })
export const controlEmotionService = (options) => publish('cabin/emotion_service/control', options)

// HMI 上的手动操作也是乘客明确指令，同样经过仲裁器
export function requestAction(device, action, value) {
  const id = Math.random().toString(16).slice(2, 14)
  publish(`cabin/cmd/request/${device}`, {
    request_id: id, source: 'hmi', priority: 'passenger_explicit', device, action, value, reason: 'HMI 手动操作',
  })
}

export const askAssistant = (text, seat = 'front_passenger') => publish('cabin/agent/ask', { text, seat })
export const cancelAssistant = () => publish('cabin/agent/cancel', {})
export const sayText = (text) => publish('cabin/input/utterance', { text, seat: 'front_passenger', simulated: true })

export function answerRecommendation(rec, accepted) {
  publish('cabin/hmi/feedback', { recommendation_id: rec.recommendation_id, accepted, kind: rec.kind })
  cabin.recommendations = cabin.recommendations.filter((r) => r !== rec)
}

export function closeNotice(notice, undo) {
  publish('cabin/hmi/feedback', { notice_id: notice.notice_id, undo })
  cabin.notices = cabin.notices.filter((n) => n !== notice)
}

async function postFile(path, field, blob, filename, signal) {
  const form = new FormData()
  form.append(field, blob, filename)
  const res = await fetch(`${EDGE_URL}${path}`, { method: 'POST', body: form, signal })
  const body = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(body.detail || `HTTP ${res.status}`)
  return body
}

// publishText=false 时服务只返回文本、不发布到总线（智能助手页拿到文本后自己提问）
export const transcribe = (blob, computeType = 'int8', publishText = true) =>
  postFile(`/asr?compute_type=${computeType}&publish_text=${publishText}`, 'audio', blob, 'speech.webm')
export const detectEmotion = (blob, signal) => postFile('/emotion/face', 'image', blob, 'frame.jpg', signal)
export function acceptDriverFrame(frame) {
  cabin.driverCameraActive = true
  cabin.driverCameraCalibrating = !!frame.calibrating
  if (!frame.calibrating) route('cabin/state/driver', frame)
}

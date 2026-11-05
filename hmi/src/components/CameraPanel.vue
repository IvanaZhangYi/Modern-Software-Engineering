<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { acceptDriverFrame, cabin, detectEmotion, EDGE_URL } from '../cabin'
import { acquireCamera, cameraError, cameraFrame, listCameras } from '../camera'
import { DRIVER_LABEL, EMOTION_LABEL } from '../labels'

const props = defineProps({ mode: { type: String, required: true } })
const driver = props.mode === 'driver'
const name = driver ? '驾驶员' : '乘客'
const video = ref(null)
const devices = ref([])
const deviceId = ref('')
const starting = ref(false)
const on = ref(false)
const error = ref('')
const result = ref(null)
let lease, socket, timer, timeout, request, generation = 0, recalibrate = false

const status = computed(() => {
  if (starting.value) return '正在连接…'
  if (!on.value) return '未开启'
  const r = result.value
  if (!r) return driver ? '正在加载驾驶员模型…' : '正在识别表情…'
  if (r.calibrating) return r.face === false ? '等待人脸，暂未标定' : `正在标定 ${r.progress}%`
  if (r.face === false) return '未检测到人脸'
  return driver ? (DRIVER_LABEL[r.level] || r.level) : (EMOTION_LABEL[r.emotion] || r.emotion)
})

async function refreshDevices() {
  try { devices.value = await listCameras() }
  catch (e) { error.value = cameraError(e) }
}

function stop() {
  generation++
  clearTimeout(timer)
  clearTimeout(timeout)
  request?.abort()
  request = null
  if (socket) {
    socket.onopen = socket.onmessage = socket.onerror = socket.onclose = null
    socket.close()
    socket = null
  }
  lease?.release()
  lease = null
  if (video.value) video.value.srcObject = null
  if (driver && (on.value || starting.value)) {
    cabin.driverCameraActive = false
    cabin.driverCameraCalibrating = false
  }
  on.value = starting.value = false
  result.value = null
  recalibrate = false
}

function fail(e) {
  stop()
  error.value = cameraError(e)
}

async function start() {
  if (starting.value || on.value) return
  error.value = ''
  starting.value = true
  const run = ++generation
  try {
    const acquired = await acquireCamera(deviceId.value)
    if (run !== generation) { acquired.release(); return }
    lease = acquired
    video.value.srcObject = acquired.stream
    await video.value.play()
    if (run !== generation) return
    acquired.stream.getVideoTracks()[0].addEventListener('ended', () => {
      if (run === generation) fail(new Error('摄像头已断开，请重新连接设备后开启。'))
    })
    await refreshDevices()
    if (run !== generation) return
    if (driver) connectDriver(run)
    else {
      on.value = true
      starting.value = false
      capturePassenger(run)
    }
  } catch (e) { if (run === generation) fail(e) }
}

function connectDriver(run) {
  const url = new URL(`${EDGE_URL.replace(/\/$/, '')}/dms/ws`)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  socket = new WebSocket(url)
  timeout = setTimeout(() => { if (run === generation) fail(new Error('驾驶员服务连接超时，请确认边缘服务已启动。')) }, 15000)
  socket.onmessage = (event) => {
    if (run !== generation) return
    clearTimeout(timeout)
    try {
      const data = JSON.parse(event.data)
      if (data.error) { fail(new Error(data.error)); return }
      if (data.ready) {
        on.value = true
        starting.value = false
      } else {
        result.value = data
        acceptDriverFrame(data)
      }
      timer = setTimeout(() => captureDriver(run), data.ready ? 0 : 120)
    } catch (e) { fail(e) }
  }
  socket.onerror = () => { if (run === generation) fail(new Error('无法连接驾驶员识别服务，请启动边缘服务并检查地址。')) }
  socket.onclose = (event) => { if (run === generation) fail(new Error(event.reason || '驾驶员识别连接已断开，请重新开启。')) }
}

async function captureDriver(run) {
  try {
    if (run !== generation || socket?.readyState !== WebSocket.OPEN) return
    timeout = setTimeout(() => { if (run === generation) fail(new Error('驾驶员识别超时，请检查边缘服务后重新开启。')) }, 15000)
    if (recalibrate) {
      recalibrate = false
      socket.send('calibrate')
      return
    }
    const blob = await cameraFrame(video.value)
    if (run !== generation) return
    if (!blob) {
      clearTimeout(timeout)
      timer = setTimeout(() => captureDriver(run), 120)
      return
    }
    socket.send(blob)
  } catch (e) { if (run === generation) fail(e) }
}

async function capturePassenger(run) {
  if (run !== generation) return
  const controller = new AbortController()
  request = controller
  timeout = setTimeout(() => controller.abort(), 30000)
  try {
    const blob = await cameraFrame(video.value)
    if (!blob || run !== generation) return
    const data = await detectEmotion(blob, controller.signal)
    if (run !== generation) return
    result.value = data
    cabin.emotion = data
    error.value = ''
  } catch (e) {
    if (run === generation) {
      result.value = null
      error.value = e.name === 'AbortError' ? '表情识别超时，将自动重试。首次使用需等待模型下载。' : `表情识别失败：${cameraError(e)}。将自动重试。`
    }
  } finally {
    if (run === generation) {
      clearTimeout(timeout)
      request = null
      timer = setTimeout(() => capturePassenger(run), 2000)
    }
  }
}

onMounted(() => {
  // 枚举不申请权限；只有点击开启才会调用 getUserMedia。
  if (navigator.mediaDevices && globalThis.isSecureContext) refreshDevices()
  navigator.mediaDevices?.addEventListener('devicechange', refreshDevices)
  window.addEventListener('pagehide', stop)
})
onBeforeUnmount(() => {
  stop()
  navigator.mediaDevices?.removeEventListener('devicechange', refreshDevices)
  window.removeEventListener('pagehide', stop)
})
</script>

<template>
  <section class="panel camera-panel" :aria-label="`${name}摄像头`">
    <h2>{{ driver ? '驾驶员摄像头' : '乘客表情' }}<span class="badge" :class="{ ok: on && !error }">{{ on ? '摄像头已开启' : '摄像头未开启' }}</span></h2>
    <div class="camera-row">
      <div class="preview">
        <video ref="video" autoplay muted playsinline :class="{ invisible: !on && !starting }" :aria-label="`${name}实时画面`" />
        <span v-if="!on && !starting" class="muted">画面未开启</span>
      </div>
      <div class="info" aria-live="polite">
        <strong>{{ status }}</strong>
        <p class="muted">{{ driver ? '正视镜头并保持睁眼 3 秒完成标定' : '每 2 秒识别一次乘客表情' }}</p>
        <p v-if="result?.infer_ms != null" class="muted num">
          <template v-if="!driver && result.face">置信度 {{ Math.round(result.confidence * 100) }}% · </template>推理 {{ result.infer_ms }} ms
        </p>
        <p v-if="result?.mqtt === false" class="warn">消息总线未连接，当前仅显示识别结果</p>
      </div>
    </div>
    <div class="controls">
      <select v-model="deviceId" :disabled="on || starting" :aria-label="`${name}摄像头设备`">
        <option value="">默认摄像头</option>
        <option v-for="(device, index) in devices" :key="device.deviceId" :value="device.deviceId">{{ device.label || `摄像头 ${index + 1}` }}</option>
      </select>
      <button class="btn" :disabled="on || starting" @click="refreshDevices">刷新</button>
      <button class="btn" @click="on || starting ? stop() : start()">{{ starting ? '取消连接' : on ? '关闭摄像头' : `打开${name}摄像头` }}</button>
      <button v-if="driver && on" class="btn" :disabled="!!result?.calibrating" @click="recalibrate = true">重新标定</button>
    </div>
    <p v-if="error" class="warn error" role="alert">{{ error }}</p>
    <slot />
    <p class="muted note">画面仅发送至配置的边缘服务，不保存录像。{{ driver ? '监测在切换页面后继续运行。' : '' }}</p>
  </section>
</template>

<style scoped>
.camera-panel { background: var(--panel-solid); box-shadow: none; backdrop-filter: none; } /* taste-skill-ignore: remove inherited glass and shadow */
.camera-row { display: flex; gap: 12px; align-items: center; }
.preview { position: relative; width: 144px; height: 108px; flex: none; background: var(--bg-0); border-radius: 8px; overflow: hidden; }
.preview video { width: 100%; height: 100%; object-fit: cover; transform: scaleX(-1); }
.preview .invisible { visibility: hidden; }
.preview > span { position: absolute; inset: 0; display: grid; place-items: center; font-size: 12px; }
.info { min-width: 0; }
.info strong { font-size: 18px; font-weight: 600; }
p { margin: 6px 0 0; font-size: 12px; line-height: 1.5; overflow-wrap: anywhere; }
.controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 12px; }
.controls select { flex: 1; min-width: 100px; width: 120px; color: var(--text); background: var(--panel-solid); border: 1px solid var(--line-strong); border-radius: 8px; font: inherit; padding: 6px; }
.controls .btn { font-size: 12px; min-height: 32px; padding: 6px 10px; }
.controls :disabled { cursor: default; color: var(--muted); }
.controls :focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.note { margin-top: 10px; }
.error { margin-top: 10px; }
@media (max-width: 480px) { .preview { width: 112px; height: 84px; } .info strong { font-size: 16px; } }
</style>

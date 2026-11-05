<script setup>
import { ref } from 'vue'
import { cabin, sayText, transcribe } from '../cabin'
import { SETTING_LABEL, formatSetting } from '../labels'

const text = ref('')
const examples = ['有点冷', '空调调高两度', '风太大了', '播放轻音乐', '有点闷，想安静一会儿']

function send(t = text.value) {
  if (!t.trim()) return
  sayText(t.trim())
  text.value = ''
}

// 按住说话：MediaRecorder 录音，松开后上传到边缘推理服务 /asr，转写结果由服务发布到总线
const recording = ref(false)
const asr = ref(null)       // 最近一次转写结果
const asrError = ref('')
let recorder, chunks = []

async function startTalk() {
  asrError.value = ''
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    chunks = []
    recorder = new MediaRecorder(stream)
    recorder.ondataavailable = (e) => e.data.size && chunks.push(e.data)
    recorder.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop())
      const blob = new Blob(chunks, { type: recorder.mimeType })
      if (blob.size < 1000) return
      try {
        asr.value = await transcribe(blob)
        if (!asr.value.text) asrError.value = '没有识别到语音'
      } catch (e) {
        asrError.value = `语音转写失败：${e.message}`
      }
    }
    recorder.start()
    recording.value = true
  } catch (e) {
    asrError.value = `无法使用麦克风：${e.message}`
  }
}

function stopTalk() {
  if (recorder && recording.value) recorder.stop()
  recording.value = false
}

const parserLabel = { local_rules: '本地解析', cloud: '云端大模型', fallback: '本地兜底规则' }
</script>

<template>
  <div class="panel">
    <h2>乘客语音</h2>
    <form class="input" @submit.prevent="send()">
      <button
        type="button"
        class="talk"
        :class="{ on: recording }"
        @pointerdown.prevent="startTalk"
        @pointerup="stopTalk"
        @pointerleave="stopTalk"
      >{{ recording ? '松开结束' : '按住说话' }}</button>
      <input v-model="text" placeholder="或输入乘客说的话，例如：有点冷" />
      <button type="submit">发送</button>
    </form>
    <div class="examples">
      <button v-for="e in examples" :key="e" @click="send(e)">{{ e }}</button>
    </div>
    <div v-if="asr" class="muted asr">
      语音转写「{{ asr.text }}」· {{ asr.model }} {{ asr.compute_type }} · 推理 {{ asr.infer_ms }} ms
    </div>
    <div v-if="asrError" class="warn asr">{{ asrError }}</div>
    <div v-if="cabin.passenger" class="result">
      <div>
        「{{ cabin.passenger.text }}」 <span class="badge">{{ cabin.passenger.intent }}</span>
        <span class="badge">{{ parserLabel[cabin.passenger.parser] || cabin.passenger.parser }}</span>
        <span v-if="cabin.passenger.latency_ms != null" class="muted"> {{ cabin.passenger.latency_ms }} ms</span>
      </div>
      <div v-if="cabin.passenger.actions.length" class="muted">
        {{ cabin.passenger.parser === 'local_rules' ? '已执行' : '建议' }} →
        <span v-for="a in cabin.passenger.actions" :key="a.device + a.action">
          {{ SETTING_LABEL[`${a.device}.${a.action}`] }} {{ formatSetting(`${a.device}.${a.action}`, a.value) }}；
        </span>
      </div>
      <div v-if="cabin.passenger.reply" class="warn">{{ cabin.passenger.reply }}</div>
    </div>
  </div>
</template>

<style scoped>
.input { display: flex; gap: 8px; }
.input input {
  flex: 1; min-width: 0; background: var(--panel-2); border: 1px solid var(--line); border-radius: 8px;
  padding: 8px 10px; color: var(--text); font: inherit;
}
.input button, .examples button {
  background: var(--panel-2); border: 1px solid var(--line); border-radius: 8px; padding: 6px 12px;
}
.input button[type='submit'] { border-color: var(--accent); color: var(--accent); }
.talk { user-select: none; touch-action: none; white-space: nowrap; }
.talk.on { background: var(--danger); border-color: var(--danger); color: #fff; }
.examples { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.examples button { font-size: 12px; padding: 4px 10px; }
.asr { margin-top: 8px; font-size: 13px; }
.result { margin-top: 12px; display: flex; flex-direction: column; gap: 4px; font-size: 14px; }
</style>

<script setup>
import { computed } from 'vue'
import { cabin, answerRecommendation, closeNotice, ui } from '../cabin'

// inline：在首页 / 智能助手页里显示全部；否则作为右下角浮层，只显示最新一条，避免挡住页面
const props = defineProps({ inline: Boolean })
const notices = computed(() => props.inline ? cabin.notices : cabin.notices.slice(0, 1))
const recs = computed(() => props.inline ? cabin.recommendations
  : cabin.notices.length ? [] : cabin.recommendations.slice(0, 1))
const more = computed(() => cabin.notices.length + cabin.recommendations.length - notices.value.length - recs.value.length)
const sourceLabel = { cloud: '云端大模型', fallback: '本地兜底规则', rules: '主动服务', assistant: '智能助手' }
</script>

<template>
  <div v-if="inline || cabin.recommendations.length || cabin.notices.length" class="stack" :class="{ floating: !inline }">
    <div v-for="n in notices" :key="n.notice_id" class="card notice">
      <div><b>{{ n.title }}</b></div>
      <div>{{ n.text }}</div>
      <div class="buttons">
        <button class="btn" @click="closeNotice(n, true)">撤销</button>
        <button class="btn" @click="closeNotice(n, false)">知道了</button>
      </div>
    </div>
    <div v-for="r in recs" :key="r.recommendation_id" class="card">
      <div class="head">
        <b>{{ r.title }}</b>
        <span class="badge">{{ sourceLabel[r.source] || r.source }}</span>
      </div>
      <div>建议：{{ r.text }}</div>
      <div v-if="r.reply" class="muted small">{{ r.reply }}</div>
      <div class="buttons">
        <button class="btn primary" @click="answerRecommendation(r, true)">确认</button>
        <button class="btn" @click="answerRecommendation(r, false)">不用了</button>
      </div>
    </div>
    <button v-if="!inline && more > 0" class="btn more" @click="ui.page = 'home'">还有 {{ more }} 条待确认 ›</button>
    <div v-if="inline && !cabin.recommendations.length && !cabin.notices.length" class="muted small empty">
      暂无待确认的推荐。乘客情绪变化、模糊请求或智能助手的建议会出现在这里。
    </div>
  </div>
</template>

<style scoped>
.stack { display: flex; flex-direction: column; gap: 8px; }
.stack.floating {
  position: fixed; right: 20px; bottom: 120px; z-index: 9; width: 330px; max-width: calc(100vw - 32px);
}
.card {
  background: rgba(16, 34, 66, 0.92); border: 1px solid rgba(56, 182, 255, 0.45); border-radius: 12px; padding: 10px 12px;
  display: flex; flex-direction: column; gap: 5px; font-size: 13px;
}
.floating .card { box-shadow: 0 10px 30px rgba(0, 0, 0, 0.5); }
.card.notice { border-color: rgba(52, 211, 153, 0.5); }
.head { display: flex; justify-content: space-between; gap: 8px; align-items: center; }
.buttons { display: flex; gap: 8px; justify-content: flex-end; }
.buttons .btn { padding: 3px 14px; font-size: 13px; }
.empty { padding: 4px 0; line-height: 1.6; }
.more { align-self: flex-end; font-size: 12px; background: rgba(16, 34, 66, 0.92); }
</style>

<script setup>
import { computed } from 'vue'
import { cabin, ui } from '../cabin'
import Icon from './Icon.vue'

const ITEMS = [
  { id: 'home', label: '首页', icon: 'home' },
  { id: 'cabin', label: '座舱环境', icon: 'cabin' },
  { id: 'assistant', label: '智能助手', icon: 'assistant' },
  { id: 'safety', label: '安全与驾驶员', icon: 'safety' },
  { id: 'coordination', label: '协同决策', icon: 'coordination' },
  { id: 'logs', label: '数据日志', icon: 'logs' },
]
// 有待确认推荐 / 安全告警时在对应入口上加提示点
const dots = computed(() => ({
  home: cabin.recommendations.length > 0,
  safety: cabin.alert.level !== 'none' || (cabin.driver.fatigue_grade ?? 0) >= 2 || cabin.driver.level === 'distracted',
}))
</script>

<template>
  <nav class="rail">
    <div class="logo">座舱</div>
    <button v-for="it in ITEMS" :key="it.id" class="item" :class="{ active: ui.page === it.id }"
            :title="it.label" @click="ui.page = it.id">
      <Icon :name="it.icon" />
      <span>{{ it.label }}</span>
      <i v-if="dots[it.id]" class="flag" />
    </button>
  </nav>
</template>

<style scoped>
.rail {
  display: flex; flex-direction: column; gap: 6px; align-items: stretch; padding: 12px 8px;
  background: linear-gradient(180deg, rgba(8, 18, 40, 0.85), rgba(6, 12, 28, 0.9));
  border-right: 1px solid var(--line);
}
.logo {
  font-weight: 800; font-size: 15px; text-align: center; padding: 8px 0 14px; letter-spacing: 0.2em;
  background: linear-gradient(135deg, #7fd4ff, #3a7bff); -webkit-background-clip: text; background-clip: text; color: transparent;
}
.item {
  position: relative; background: none; border: 1px solid transparent; border-radius: 14px;
  display: flex; flex-direction: column; align-items: center; gap: 4px; padding: 10px 2px; color: var(--muted);
  font-size: 11px; transition: color 0.15s, background 0.15s;
}
.item:hover { color: var(--text); }
.item.active {
  color: #fff; border-color: rgba(56, 182, 255, 0.45);
  background: linear-gradient(160deg, rgba(56, 182, 255, 0.28), rgba(47, 123, 255, 0.12));
  box-shadow: 0 0 18px rgba(56, 182, 255, 0.18);
}
.flag { position: absolute; top: 8px; right: 14px; width: 7px; height: 7px; border-radius: 50%; background: var(--warn); }

@media (max-width: 760px) {
  .rail { flex-direction: row; justify-content: space-around; padding: 6px; border-right: none; border-top: 1px solid var(--line); }
  .logo { display: none; }
  .item { flex: 1; padding: 6px 0; }
  .flag { right: 30%; }
}
</style>

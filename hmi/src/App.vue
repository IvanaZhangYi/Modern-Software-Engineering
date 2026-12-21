<script setup>
import { onMounted } from 'vue'
import { cabin, connect, ui } from './cabin'
import NavRail from './components/NavRail.vue'
import StatusBar from './components/StatusBar.vue'
import ClimateBar from './components/ClimateBar.vue'
import AlertOverlay from './components/AlertOverlay.vue'
import RecommendCards from './components/RecommendCards.vue'
import HomePage from './pages/HomePage.vue'
import CabinPage from './pages/CabinPage.vue'
import AssistantPage from './pages/AssistantPage.vue'
import SafetyPage from './pages/SafetyPage.vue'
import CoordinationPage from './pages/CoordinationPage.vue'
import LogPage from './pages/LogPage.vue'

const PAGES = { home: HomePage, cabin: CabinPage, assistant: AssistantPage, safety: SafetyPage, coordination: CoordinationPage, logs: LogPage }
onMounted(connect)
</script>

<template>
  <div class="screen" :class="{ critical: cabin.alert.level === 'critical' || cabin.driver.level === 'asleep' }">
    <NavRail class="nav" />
    <div class="main">
      <StatusBar />
      <main class="page">
        <KeepAlive><component :is="PAGES[ui.page]" /></KeepAlive>
      </main>
      <ClimateBar />
    </div>
    <AlertOverlay />
    <!-- 首页和智能助手页把推荐卡片放在页面里，其他页面用右下角浮层 -->
    <RecommendCards v-if="!['home', 'assistant'].includes(ui.page)" />
  </div>
</template>

<style scoped>
.screen {
  height: 100vh; display: grid; grid-template-columns: 84px minmax(0, 1fr);
  box-shadow: inset 0 0 0 3px transparent; transition: box-shadow 0.2s;
}
.screen.critical { box-shadow: inset 0 0 0 3px var(--danger), inset 0 0 60px rgba(255, 93, 108, 0.25); }
.main { display: flex; flex-direction: column; min-width: 0; min-height: 0; padding: 0 12px; }
.page { flex: 1; min-height: 0; padding: 4px 4px 12px; }
@media (max-width: 760px) {
  .screen { height: auto; min-height: 100vh; grid-template-columns: 1fr; grid-template-rows: 1fr auto; }
  .nav { grid-row: 2; position: sticky; bottom: 0; z-index: 5; }
  .main { padding: 0 8px; }
}
@media (max-width: 1000px) {
  .screen { height: auto; min-height: 100vh; }
  :global(body) { overflow: auto; }
}
</style>

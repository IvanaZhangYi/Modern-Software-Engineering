<script setup>
import ClimatePanel from '../components/ClimatePanel.vue'
import EmotionPanel from '../components/EmotionPanel.vue'
import VoicePanel from '../components/VoicePanel.vue'
</script>

<template>
  <div class="cabin">
    <ClimatePanel class="climate" />
    <div class="side">
      <EmotionPanel />
      <VoicePanel />
    </div>
  </div>
</template>

<style scoped>
.cabin { height: 100%; display: grid; grid-template-columns: 1.35fr 1fr; gap: 12px; min-height: 0; }
.climate { min-height: 0; overflow: hidden; }
.side { display: flex; flex-direction: column; gap: 12px; min-height: 0; }
@media (max-width: 1000px) { .cabin { height: auto; grid-template-columns: 1fr; } }
</style>

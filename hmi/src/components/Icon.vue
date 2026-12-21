<script setup>
// 自绘的线性图标（24×24 视窗，描边 1.8）
defineProps({ name: String, size: { type: Number, default: 22 } })

const PATHS = {
  home: 'M4 11 12 4l8 7M6 9.5V20h4.5v-5h3v5H18V9.5',
  cabin: 'M5 18V9a3 3 0 0 1 3-3h1.5l1 2h3l1-2H16a3 3 0 0 1 3 3v9M4 18h16M8 13h8',
  assistant: 'M5 6h14v9H9l-4 3.5zM9 10h.01M12 10h.01M15 10h.01',
  safety: 'M12 3 5 6v5c0 4.5 3 8 7 10 4-2 7-5.5 7-10V6zM9 12l2 2 4-4',
  coordination: 'M9 5a3 3 0 1 0 6 0a3 3 0 1 0-6 0M2 18a3 3 0 1 0 6 0a3 3 0 1 0-6 0M16 18a3 3 0 1 0 6 0a3 3 0 1 0-6 0M10 8 6 15M14 8l4 7M8 18h8',
  logs: 'M6 4h9l3 3v13H6zM9 10h6M9 13.5h6M9 17h4',
  fan: 'M12 12m-1.6 0a1.6 1.6 0 1 0 3.2 0a1.6 1.6 0 1 0-3.2 0M12 10.4C11 7 12.5 4.5 15 5c1.7.4 1.3 3-1.4 5.4M13.6 12c3.4-1 5.9.5 5.4 3-.4 1.7-3 1.3-5.4-1.4M12 13.6c1 3.4-.5 5.9-3 5.4-1.7-.4-1.3-3 1.4-5.4M10.4 12C7 13 4.5 11.5 5 9c.4-1.7 3-1.3 5.4 1.4',
  recirc: 'M5 12a7 7 0 0 1 12-5l2 2M19 5v4h-4M19 12a7 7 0 0 1-12 5l-2-2M5 19v-4h4',
  fresh: 'M3 9h11a3 3 0 1 0-3-3M3 13h15a3 3 0 1 1-3 3M3 17h7',
  seat: 'M8 4h3l1 9h5l1.5 6M8 4 7 13l2 6h9M7 21h12',
  music: 'M9 18V6l10-2v12M9 18a2.5 2.5 0 1 1-2.5-2.5A2.5 2.5 0 0 1 9 18zm10-2a2.5 2.5 0 1 1-2.5-2.5A2.5 2.5 0 0 1 19 16z',
  up: 'M6 15l6-6 6 6',
  down: 'M6 9l6 6 6-6',
  mic: 'M12 4a3 3 0 0 0-3 3v5a3 3 0 0 0 6 0V7a3 3 0 0 0-3-3zM6 11a6 6 0 0 0 12 0M12 17v3',
  send: 'M4 12l16-7-6 16-3-7z',
  stop: 'M7 7h10v10H7z',
  camera: 'M4 8h3l2-2h6l2 2h3v11H4zM12 16.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z',
  eye: 'M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 14.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z',
  car: 'M5 16h14M6 16l1.5-5h9L18 16M5 16v3h2v-2h10v2h2v-3M8 13.5h.01M16 13.5h.01',
  leaf: 'M5 19c0-8 5-13 14-14-1 9-6 14-14 14zM5 19l7-7',
  bulb: 'M9 17h6M10 20h4M12 3a6 6 0 0 0-3.5 10.9V16h7v-2.1A6 6 0 0 0 12 3z',
}
</script>

<template>
  <svg :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"
       stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path :d="PATHS[name]" />
  </svg>
</template>

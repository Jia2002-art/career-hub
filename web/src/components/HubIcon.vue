<script setup lang="ts">
const paths = {
  posts: 'M3 4h7v7H3z M14 4h7v5h-7z M3 15h7v5H3z M14 13h7v7h-7z',
  profile: 'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M4 21v-1a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v1',
  stats: 'M4 3v17h17 M9 15v-5 M14 15V5 M19 15v-3',
  resumes: 'M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z M14 3v5h5 M9 12h6 M9 16h4',
  generate: 'M10 4c1 6 2 7 8 8-6 1-7 2-8 8-1-6-2-7-8-8 6-1 7-2 8-8z M19 2v6 M16 5h6 M19 17v4 M17 19h4',
  diagnose: 'M11 19a8 8 0 1 1 0-16 8 8 0 1 1 0 16 M17 17l4 4 M7 11h2l1.5-3 2 6 1.5-3h1',
  apps: 'M5 7h14q2 0 2 2v10q0 2-2 2H5q-2 0-2-2V9q0-2 2-2z M9 7V4h6v3 M3 12q9 4 18 0 M12 13v3',
  search: 'M10.5 18a7.5 7.5 0 1 1 0-15 7.5 7.5 0 1 1 0 15 M16 16l5 5',
  bookmark: 'M6 5q0-2 2-2h8q2 0 2 2v16l-6-4-6 4z',
  plus: 'M5 12h14 M12 5v14',
  close: 'M6 6l12 12 M6 18 18 6',
  arrow: 'M4 12h16 M14 6l6 6-6 6',
  folder: 'M3 7V5q0-1 1-1h6l2 3h8q1 0 1 1v10q0 2-2 2H5q-2 0-2-2V7z M3 10h18',
  camera: 'M3 9q0-2 2-2h3l2-3h4l2 3h3q2 0 2 2v9q0 2-2 2H5q-2 0-2-2z M16 13a4 4 0 1 1-8 0 4 4 0 1 1 8 0',
  upload: 'M12 16V3 M7 8l5-5 5 5 M4 15v4q0 2 2 2h12q2 0 2-2v-4',
  download: 'M12 3v13 M7 11l5 5 5-5 M4 15v4q0 2 2 2h12q2 0 2-2v-4',
  menu: 'M3 6h18 M3 12h18 M3 18h18',
  chat: 'M4 5h16q2 0 2 2v9q0 2-2 2H9l-5 4V7q0-2 2-2z M8 10h8 M8 13h5',
  jobs: 'M4 7h16q1 0 1 1v11q0 1-1 1H4q-1 0-1-1V8q0-1 1-1z M9 7V5q0-1 1-1h4q1 0 1 1v2 M3 12h18',
  autofill: 'M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2 M9 5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v1H9z M9 12h6 M9 16h4',
}

defineProps<{ name: keyof typeof paths }>()
</script>

<template>
  <svg class="hub-icon" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"
       stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path :d="paths[name]" />
  </svg>
</template>

<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import ProgressBar from 'primevue/progressbar'
import {libraryProgress, publicationMeter, type ProgressJob} from './library-form'

const props = defineProps<{job:ProgressJob, checked:number}>()
const measure=publicationMeter()
const rate=ref('')
watch(()=>props.checked, at=>{rate.value=measure(props.job,at)}, {immediate:true})
const progress = computed(() => libraryProgress(props.job))
const retry = computed(() => Date.parse(props.job.retryafter || '') > props.checked)
const formatted = (timestamp:string) => new Date(timestamp).toLocaleString('nl-BE',
  {day:'2-digit', month:'2-digit', hour:'2-digit', minute:'2-digit', second:'2-digit'})
</script>

<template>
  <div v-if="progress" class="progress" :class="{waiting:retry && progress.active}">
    <div class="line" aria-live="polite">
      <strong>{{progress.heading}}</strong>
      <b v-if="progress.percent!==null">{{progress.percent}}%</b>
    </div>
    <ProgressBar :aria-label="progress.heading" :showValue="false"
      :mode="progress.percent===null?'indeterminate':'determinate'" :value="progress.percent ?? undefined" />
    <div class="line">
      <span>{{progress.detail}}</span>
      <small v-if="job.lastchange">Laatste wijziging {{formatted(job.lastchange)}}</small>
    </div>
    <small v-if="rate">{{rate}}</small>
    <p v-if="progress.active && retry && job.retryafter">SharePoint vraagt om te wachten. Automatische hervatting vanaf {{formatted(job.retryafter)}}.</p>
    <small v-else-if="job.phase==='inventorying' && progress.percent===null">Het totaal is bekend zodra alle mappen zijn doorzocht.</small>
  </div>
</template>

<style scoped>
.progress{background:#f0f8f6;padding:1rem;border-radius:.5rem;margin:.9rem 0}
.line{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:baseline;gap:.25rem .75rem}
.line b{color:#00634c;font-variant-numeric:tabular-nums}
.progress :deep(.p-progressbar){height:.65rem;background:#d3e6e2;margin:.55rem 0}
.progress :deep(.p-progressbar-value){background:#008365}
.waiting{background:#fff7e6}
.waiting :deep(.p-progressbar-value){background:#a56200}
@media (prefers-reduced-motion:reduce){.progress :deep(.p-progressbar-value),.progress :deep(.p-progressbar-value::before),.progress :deep(.p-progressbar-value::after){animation:none;transition:none}}
</style>

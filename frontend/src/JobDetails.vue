<script setup lang="ts">
import {ref} from 'vue'
import FileLog from './FileLog.vue'
import type {JobRow} from './job-overview'

const props=defineProps<{job:JobRow,api:(action:string,data:object,signal:AbortSignal)=>Promise<any>}>()
const showLog=ref(false)
const overview=ref<HTMLButtonElement>()
const log=ref<HTMLButtonElement>()
function navigate(event:KeyboardEvent){
  if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return
  event.preventDefault()
  showLog.value=event.key==='End'||(event.key!=='Home'&&!showLog.value)
  const focus=showLog.value?log:overview
  focus.value?.focus()
}
</script>

<template>
  <template v-if="props.job.fileLog">
    <div role="tablist" aria-label="Opdrachtgegevens" @keydown="navigate">
      <button ref="overview" type="button" role="tab" :id="'summary-tab-'+job.job" :aria-selected="!showLog"
        :aria-controls="'summary-'+job.job" :tabindex="showLog?-1:0" @click="showLog=false">Overzicht</button>
      <button ref="log" type="button" role="tab" :id="'log-tab-'+job.job" :aria-selected="showLog"
        :aria-controls="'log-'+job.job" :tabindex="showLog?0:-1" @click="showLog=true">Bestandslogboek</button>
    </div>
    <div role="tabpanel" :id="'summary-'+job.job" :aria-labelledby="'summary-tab-'+job.job" :hidden="showLog" tabindex="0">
      <slot/>
    </div>
    <div role="tabpanel" :id="'log-'+job.job" :aria-labelledby="'log-tab-'+job.job" :hidden="!showLog" tabindex="0">
      <FileLog v-if="showLog" :job="job" :api="api"/>
    </div>
  </template>
  <slot v-else/>
</template>

<style scoped>
[role=tablist]{display:flex;flex-wrap:wrap;gap:.45rem;border-bottom:1px solid #ccdadd;margin:.9rem 0}
button{color:#395868;background:none;font:inherit;font-weight:600;cursor:pointer;padding:.55rem .65rem;border:none;border-bottom:3px solid transparent}
button[aria-selected=true]{border-bottom-color:#047857;color:#046447}
button:focus-visible,[role=tabpanel]:focus-visible{outline:2px solid #047857;outline-offset:3px}
</style>

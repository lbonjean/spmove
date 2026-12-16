<script setup lang="ts">
import {onUnmounted, ref} from 'vue'
import Button from 'primevue/button'
import type {JobRow} from './job-overview'

type Counts={job:string,documents:number|null,creations:number|null,errors:number|null,warnings:number|null}
const props=defineProps<{job:JobRow,api:(action:string,data:object,signal:AbortSignal)=>Promise<Counts>}>()
const counts=ref<Counts>()
const loading=ref(false)
const failed=ref(false)
const controller=new AbortController()
const format=(value:number|null)=>value===null?'Onbekend':value.toLocaleString('nl-BE')

async function read(){
  if(loading.value || counts.value || !props.job.canReadReceipt)return
  loading.value=true
  failed.value=false
  try{
    const {job, revision}=props.job
    const result=await props.api('import-receipt',{job,revision},controller.signal)
    if(controller.signal.aborted)return
    if(result.job!==job || ![result.documents,result.creations,result.errors,result.warnings]
      .every(n=>n===null || (Number.isSafeInteger(n) && n>=0)))throw Error()
    counts.value=result
  }catch{
    if(!controller.signal.aborted)failed.value=true
  }finally{loading.value=false}
}
onUnmounted(()=>controller.abort())
</script>

<template>
  <div class="receipt" :aria-busy="loading">
    <Button v-if="!counts" type="button" label="Importtellers bekijken" outlined size="small"
      :loading="loading" :disabled="loading" @click="read"/>
    <p v-if="failed" role="alert">De eindtellers van deze import zijn niet beschikbaar. De opdracht blijft ongewijzigd.</p>
    <div v-if="counts" role="status">
      <strong>SharePoint-import van dit pakket</strong>
      <dl>
        <div><dt>Documenten</dt><dd>{{format(counts.documents)}}</dd></div>
        <div><dt>Inclusief versies</dt><dd>{{format(counts.creations)}}</dd></div>
        <div><dt>Fouten</dt><dd>{{format(counts.errors)}}</dd></div>
        <div><dt>Waarschuwingen</dt><dd>{{format(counts.warnings)}}</dd></div>
      </dl>
      <small>Deze tellers bevestigen alleen wat SharePoint over de import meldt. De plaatsing in de doelmap blijft onbevestigd.</small>
    </div>
  </div>
</template>

<style scoped>
.receipt{margin:.85rem 0}
.receipt [role=status]{background:#f4f6f7;padding:.85rem 1rem;border-radius:.5rem}
dl{display:flex;flex-wrap:wrap;gap:.45rem 1.5rem;margin:.5rem 0}
dt{color:#465e68;font-size:.9rem}
dd{font-weight:600;margin:0;font-variant-numeric:tabular-nums}
</style>

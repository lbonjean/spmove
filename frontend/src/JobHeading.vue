<script setup lang="ts">
import Button from 'primevue/button'
import {phaseLabel, stopLabel, type JobRow} from './job-overview'
import {volume} from './library-form'
import LibraryProgress from './LibraryProgress.vue'

defineProps<{job:JobRow & {file?:string}, administrative:boolean, busy:boolean, checked:number}>()
const emit=defineEmits<{decide:[action:'stop'|'archive']}>()
const format=(value:string)=>new Date(value).toLocaleString('nl-BE', {dateStyle:'short',timeStyle:'medium'})
</script>

<template>
  <div class="job-title">
    <h3>{{job.kind==='library'||administrative?job.sourcename+' → '+job.destname:job.file || 'Eén bestand'}}</h3>
    <span class="phase" :class="{attention:['review','failed','indeterminate','mismatch'].includes(job.phase)}">{{phaseLabel(job)}}</span>
    <span v-if="job.archived" class="archived">Gearchiveerd</span>
  </div>
  <p class="owner" v-if="administrative">Ingediend door {{job.submitterLabel}} · {{job.scopeformat?'Selectie':job.kind==='library'?'Bibliotheek':'Eén bestand'}}</p>
  <small>{{job.job}}<template v-if="job.lastchange"> · Bijgewerkt op {{format(job.lastchange)}}</template></small>
  <details v-if="administrative" class="tenant">
    <summary>Tenant- en gebruikersgegevens</summary>
    <small>Brontenant · {{job.sourceTenant}}</small>
    <small>Doeltenant · {{job.destinationTenant}}</small>
    <small>Indiener · {{job.submitter}}</small>
  </details>
  <p v-if="job.phase==='stopping'" role="status">De Worker stopt nieuw werk en volgt eerder ingediende imports verder op.</p>
  <p v-if="['review','indeterminate'].includes(job.phase)" role="alert">Het resultaat is onzeker. Controleer de openstaande acties voordat je de bestemming opnieuw gebruikt.</p>
  <p v-if="job.remaining">{{job.remaining==='unknown'?'Aantal onverwerkte documenten onbekend.':'Nog niet verwerkt · '+job.remaining}}</p>
  <template v-if="administrative">
    <LibraryProgress v-if="job.kind==='library'" :job="job" :checked="checked"/>
    <p v-if="job.importactive!=null">Importpakketten in behandeling {{job.importactive}}<template v-if="job.importlimit">/{{job.importlimit}}</template><template v-if="job.importwaiting!=null"> · wachtend {{job.importwaiting}}</template></p>
    <p v-if="job.created!=null || job.failed!=null" class="outcomes">
      <span v-if="job.created!=null">Aangemaakt {{job.created}}</span>
      <span v-if="job.updated!=null">Bijgewerkt {{job.updated}}</span>
      <span v-if="job.skipped!=null">Overgeslagen {{job.skipped}}</span>
      <span v-if="job.conflicted!=null">Conflicten {{job.conflicted}}</span>
      <span v-if="job.failed!=null">Mislukt {{job.failed}}</span>
      <span v-if="job.writtenbytes!=null">Geschreven {{volume(job.writtenbytes)}}</span>
    </p>
    <p v-if="job.revisions!=null">{{job.revisions}} versies gecontroleerd · {{job.differences || 0}} afwijkingen</p>
    <p v-if="job.phase==='failed' || Number(job.failed)>0">De indiener kan de foutdetails controleren.</p>
  </template>
  <div v-if="job.canStop || job.canArchive" class="actions">
    <Button v-if="job.canStop" type="button" :label="stopLabel(job)" severity="danger" outlined size="small"
      :disabled="busy" @click="emit('decide','stop')"/>
    <Button v-if="job.canArchive" type="button" :label="job.archived?'Uit archief halen':'Archiveren'" size="small"
      outlined severity="secondary" :disabled="busy" @click="emit('decide','archive')"/>
  </div>
</template>

<style scoped>
.job-title,.actions,.outcomes{display:flex;gap:.45rem .9rem;align-items:center;flex-wrap:wrap}
h3{margin:0 auto 0 0;font-size:1.05rem}
.owner{margin:.5rem 0 0}
.phase,.archived{font-size:.82rem;font-weight:600;border-radius:.35rem;padding:.18rem .62rem}
.phase{background:#e2f5ee;color:#126346}
.archived{background:#e7edf1;color:#3c5161}
.attention{background:#fff0d6;color:#80511c}
.actions{margin-top:.85rem}
.tenant{margin:.6rem 0;color:#465e68;font-size:.95rem}
summary{cursor:pointer}
</style>

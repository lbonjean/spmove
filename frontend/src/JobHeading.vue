<script setup lang="ts">
import Button from 'primevue/button'
import {phaseLabel, reviewMessage, stopLabel, type JobRow, type JobChange} from './job-overview'

defineProps<{job:JobRow & {file?:string}, administrative:boolean, busy:boolean, checked:number}>()
const emit=defineEmits<{decide:[action:JobChange]}>()
const format=(value:string)=>new Date(value).toLocaleString('nl-BE', {dateStyle:'short',timeStyle:'medium'})
</script>

<template>
  <div class="job-title">
    <h3>{{job.kind==='library'?job.sourcename+' → '+job.destname:job.file || 'Eén bestand'}}</h3>
    <span class="phase" :class="{attention:['review','failed','indeterminate','mismatch'].includes(job.phase)}">{{phaseLabel(job)}}</span>
    <span v-if="job.archived" class="archived">Gearchiveerd</span>
  </div>
  <p v-if="job.destpath" class="location">Doelmap · {{job.destpath}}</p>
  <p class="owner" v-if="administrative">Ingediend door {{job.submitterLabel}} · {{job.scopeformat?'Selectie':job.kind==='library'?'Bibliotheek':'Eén bestand'}}</p>
  <small>{{job.job}}<template v-if="job.lastchange"> · Bijgewerkt op {{format(job.lastchange)}}</template></small>
  <details v-if="administrative" class="tenant">
    <summary>Tenant- en gebruikersgegevens</summary>
    <small>Brontenant · {{job.sourceTenant}}</small>
    <small>Doeltenant · {{job.destinationTenant}}</small>
    <small>Indiener · {{job.submitter}}</small>
  </details>
  <p v-if="job.phase==='pausing'" role="status">Er starten geen nieuwe imports. Zodra de lopende imports zijn afgerond, kun je hervatten.</p>
  <p v-if="job.phase==='paused'" role="status">De voortgang is opgeslagen. De doelbibliotheek blijft gereserveerd.</p>
  <p v-if="job.phase==='stopping'" role="status">De Worker stopt nieuw werk en volgt eerder ingediende imports verder op.</p>
  <p v-if="['review','indeterminate'].includes(job.phase)" class="review">{{reviewMessage(job)}}</p>
  <p v-if="job.remaining">{{job.remaining==='unknown'?'Aantal onverwerkte documenten onbekend.':'Nog niet verwerkt · '+job.remaining}}</p>
  <div v-if="job.canStop || job.canArchive || job.canPause || job.canResume || job.canRelease" class="actions">
    <Button v-if="job.canPause && !administrative" type="button" label="Pauzeren" outlined size="small"
      :disabled="busy" @click="emit('decide','pause')"/>
    <Button v-if="!administrative && job.canResume" type="button" label="Hervatten" size="small"
      :disabled="busy" @click="emit('decide','resume')"/>
    <Button v-if="job.canStop" type="button" :label="stopLabel(job)" severity="danger" outlined size="small"
      :disabled="busy" @click="emit('decide','stop')"/>
    <Button v-if="!administrative && job.archived && job.canRelease && !job.released"
      type="button" label="Reservering vrijgeven" size="small" outlined severity="warn"
      :disabled="busy" @click="emit('decide','release')"/>
    <Button v-if="job.canArchive" type="button" :label="job.archived?'Uit archief halen':'Archiveren'" size="small"
      outlined severity="secondary" :disabled="busy" @click="emit('decide','archive')"/>
  </div>
</template>

<style scoped>
.review{padding:.75rem 1rem;border-inline-start:3px solid #aa5a15;background:#fff7ed;color:#713f12}
.job-title,.actions{display:flex;gap:.45rem .9rem;align-items:center;flex-wrap:wrap}
h3{margin:0 auto 0 0;font-size:1.05rem}
.location,.owner{margin:.5rem 0 0}
.phase,.archived{font-size:.82rem;font-weight:600;border-radius:.35rem;padding:.18rem .62rem}
.phase{background:#e2f5ee;color:#126346}
.archived{background:#e7edf1;color:#3c5161}
.attention{background:#fff0d6;color:#80511c}
.actions{margin-top:.85rem}
.tenant{margin:.6rem 0;color:#465e68;font-size:.95rem}
summary{cursor:pointer}
</style>

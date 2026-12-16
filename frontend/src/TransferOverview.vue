<script setup lang="ts">
import {computed} from 'vue'
import {downloadDetail, transferRows, type ProgressJob, type Limits} from './library-form'

const props=defineProps<{job:ProgressJob & {downloadactive?:number},limits:Limits}>()
const rows=computed(()=>transferRows(props.job))
const detail=computed(()=>downloadDetail(props.job))
</script>

<template>
 <div v-if="rows.length" class="overview">
  <div class="top">
   <strong>Pakketten per fase</strong>
   <span>Download {{job.downloadactive || 0}}/{{limits.download}} · Upload en import {{job.importactive || 0}}/{{job.importlimit || limits.upload}}</span>
  </div>
  <ol aria-label="Pakketten per fase">
   <li v-for="row in rows" :key="row.key" :class="{active:row.packages}">
    <span>{{row.title}}</span>
    <b>{{row.packages}} <span>{{row.packages===1?'pakket':'pakketten'}}</span></b>
    <span>{{row.files}} doc.</span>
    <span>{{row.size}}</span>
   </li>
  </ol>
  <small>Het volume telt hele pakketten. Voor de pakketten bij SharePoint is de eindstatus nog onbekend.</small>
  <small v-if="job.awaitingverification">Bij publicatie {{job.awaitingverification===1?'wacht 1 pakket':('wachten '+job.awaitingverification+' pakketten')}} nog op {{job.copyflow?'plaatsing':'controle'}}.</small>
  <small v-if="job.importlimit && Number(job.importlimit)<limits.upload">Momenteel zijn {{job.importlimit}} van de {{limits.upload}} ingestelde importplaatsen beschikbaar.</small>
  <small v-if="job.transfer?.folderhold===true">De worker wacht met nieuwe mappen tot SharePoint de gereserveerde lijstnummers heeft verwerkt.</small>
 </div>
 <template v-else>
  <p>Actieve pakketten · download {{job.downloadactive || 0}} van {{limits.download}} · upload en import {{job.importactive || 0}} van {{limits.upload}}</p>
  <p v-if="job.submitted!=null">Pakketten · upload en indiening {{job.uploading}} · bij SharePoint ingediend, wachtend op eindstatus {{job.submitted}} · wachtend op {{job.copyflow?'plaatsing':'controle'}} {{job.awaitingverification}}</p>
  <small>De downloadteller omvat alle documenten in een pakket tot het hele pakket is opgehaald.</small>
 </template>
 <p v-if="detail" class="queue">{{detail}}</p>
</template>

<style scoped>
.overview{container-type:inline-size;font-variant-numeric:tabular-nums}
.top{display:flex;align-items:baseline;justify-content:space-between;gap:.3rem 1rem;flex-wrap:wrap}
.top span,.queue{font-size:.875rem;color:#395360}
ol{list-style:none;padding:0;display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:.35rem;margin:.5rem 0}
li{display:flex;flex-direction:column;border-top:3px solid #d5dfe2;background:#f4f6f7;border-radius:.2rem;padding:.45rem .55rem;font-size:.81rem;color:#4a6270;overflow-wrap:anywhere}
li.active{border-color:#008365;color:#18323c;background:#eef7f4}
li>span:first-child{font-weight:600}
li b{font-size:1.28rem}
li b span{font-size:.77rem;font-weight:400}
small+small{margin-top:.18rem}
@container (max-width:43rem){ol{grid-template-columns:repeat(3,minmax(0,1fr))}}
@container (max-width:21rem){ol{grid-template-columns:repeat(2,minmax(0,1fr))}}
</style>

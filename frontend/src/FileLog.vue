<script setup lang="ts">
import {onMounted, onUnmounted, ref} from 'vue'
import type {JobRow} from './job-overview'

const props=defineProps<{
  job:JobRow
  api:(action:string,data:object,signal:AbortSignal)=>Promise<Page>
}>()
type Row={
  path:string
  outcome:'created'|'failed'|'conflicted'|'indeterminate'
  reason:string
  fields:string
  expected:string
  staged:string
  destination:string
}
type Page={job:string,rows:Row[],pending:boolean,after:string|null}

const states={
  created:'Gekopieerd met afwijking',failed:'Mislukt',
  conflicted:'Conflict',indeterminate:'Onzeker resultaat',
}
const fields:Record<string,string>={
  bytes:'bestandsgrootte', utc:'wijzigingsdatum', authorId:'auteur', missing:'ontbrekende versie',
  unexpected:'extra versie', duplicate:'dubbele versie', count:'aantal versies', sha256:'inhoud',
  'version-label':'versienummer', 'version-author':'versieauteur', 'version-time':'versiedatum',
  'version-size':'versiegrootte', 'version-list':'versielijst', invalidSize:'ongeldige grootte',
  missingETag:'ontbrekend wijzigingskenmerk', etag:'wijzigingskenmerk', identity:'bestandsidentiteit',
  'path-guid':'bestandsidentiteit', 'path-item':'bestandspad', 'path-missing':'ontbrekend bestandspad',
}
const reasons:Record<string,string>={
  ImportErrors:'SharePoint meldt een importfout', FatalError:'SharePoint heeft de import afgebroken',
  MetadataDifference:'De metadata wijken af', mismatch:'De controle is mislukt',
  SourceChangedSincePreview:'De bron is gewijzigd', ExistingDestinationUnverified:'Bestaand bestand beschermd',
  DestinationChangedBeforePublish:'Het doel is gewijzigd', DestinationFolderConflict:'De doelmap wijkt af',
  DispatchUnconfirmed:'Indiening niet bevestigd', ImportStatusUnavailable:'Importstatus onbekend',
  HTTP400:'Ongeldig verzoek', HTTP401:'Aanmelding vereist', HTTP403:'Toegang geweigerd',
  HTTP404:'Bestand niet gevonden', HTTP409:'De bewerking geeft een conflict',
  HTTP412:'Het bestand is intussen gewijzigd', HTTP423:'Het bestand is vergrendeld',
  HTTP429:'De dienst beperkt het aantal aanvragen', HTTP503:'De dienst is tijdelijk niet beschikbaar',
  SourceMalwareFlag:'De bron meldt mogelijke schadelijke inhoud',
  SourcePendingOperations:'Het bronbestand wordt nog verwerkt',
  StagedIdentityMismatch:'De tijdelijke kopie komt niet overeen met de opdracht',
  VerifiedStagingChanged:'De tijdelijke kopie is intussen gewijzigd',
  PublishedIdentityMismatch:'Het doelbestand komt niet overeen met de opdracht',
  PublishedVerificationMismatch:'De controle op de bestemming is mislukt',
  SourceItemForbidden:'Geen toegang tot het bronbestand', Other:'Geen verdere details beschikbaar',
}
const numbers=new Intl.NumberFormat('nl-BE')
const size=(n:string)=>n?numbers.format(BigInt(n))+' B':'—'
function detail(row:Row){
  const cause=reasons[row.reason] || row.reason
  const names=row.fields.split(',').filter(Boolean).map(field=>fields[field]||field)
  return [cause,...names].join(' · ')
}
const page=ref<Page>()
const starts=ref([''])
const busy=ref(false)
const failed=ref(false)
const updated=ref('')
const controller=new AbortController()
let timer:number
let loadedFor=''
function issueVersion(){
  const {phase,reported,failed,conflicted}=props.job
  return [phase,reported,failed,conflicted].join('/')
}
async function load(cursors=starts.value){
  if(busy.value)return
  const requestedFor=issueVersion()
  busy.value=true
  try{
    const result=await props.api('file-log',{job:props.job.job,after:cursors.at(-1)},controller.signal)
    if(controller.signal.aborted)return
    if(result.job!==props.job.job || !Array.isArray(result.rows))throw Error()
    starts.value=cursors
    page.value=result
    loadedFor=requestedFor
    failed.value=false
    updated.value=new Date().toLocaleTimeString('nl-BE')
  }catch{
    if(!controller.signal.aborted)failed.value=true
  }finally{busy.value=false}
}
function refresh(){
  if(document.hidden)return
  // The final summary can arrive while a request for the previous page is in flight.
  if(!page.value || page.value.pending || failed.value || loadedFor!==issueVersion())void load()
}
onMounted(()=>{
  void load()
  timer=window.setInterval(refresh,30_000)
  document.addEventListener('visibilitychange',refresh)
})
onUnmounted(()=>{
  window.clearInterval(timer)
  document.removeEventListener('visibilitychange',refresh)
  controller.abort()
})
</script>

<template>
  <div class="log" :aria-busy="busy">
    <div class="line">
      <small>Alleen bestanden met een melding. Je kunt deze zelf in SharePoint controleren.</small>
      <button type="button" :disabled="busy" @click="load()">Logboek vernieuwen</button>
    </div>
    <p v-if="failed" role="alert">Het bestandslogboek kon niet worden vernieuwd. De kopie loopt onafhankelijk van het logboek.</p>
    <p v-else-if="!page" role="status">Logboek ophalen…</p>
    <p v-else-if="page.pending" role="status">Nieuwe meldingen worden verwerkt.</p>
    <p v-else-if="!page.rows.length" role="status">Geen meldingen op deze pagina.</p>
    <table v-if="page?.rows.length">
      <caption>Bestanden met een melding</caption>
      <thead><tr><th scope="col">Pad in bronbibliotheek</th><th scope="col">Resultaat en melding</th><th scope="col">Grootte in bytes</th></tr></thead>
      <tbody>
        <tr v-for="(row,i) in page.rows" :key="i">
          <th scope="row"><bdi>{{row.path || 'Onbekend pad'}}</bdi></th>
          <td><strong>{{states[row.outcome]}}</strong><br>{{detail(row)}}</td>
          <td>
            <div>Bron · {{size(row.expected)}}</div>
            <div v-if="row.staged">Tijdelijk · {{size(row.staged)}}</div>
            <div v-if="row.destination">Doel · {{size(row.destination)}}</div>
          </td>
        </tr>
      </tbody>
    </table>
    <div v-if="page" class="line">
      <small>Pagina {{starts.length}} · opgehaald om {{updated}}</small>
      <div v-if="starts.length>1 || page.after" class="pager">
        <button type="button" :disabled="busy || starts.length===1" @click="load(starts.slice(0,-1))">Vorige pagina</button>
        <button type="button" :disabled="busy || !page.after" @click="page.after && load([...starts,page.after])">Volgende pagina</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.log{min-width:0;color:#15394a}
.line,.pager{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:.45rem}
.line{margin:.75rem 0}
small{color:#486270}
button{color:#046447;cursor:pointer;background:white;font:inherit;border:1px solid #9bb9b5;border-radius:.35rem;padding:.4rem .65rem}
button:disabled{opacity:.55;cursor:default}
button:focus-visible{outline:2px solid #047857;outline-offset:3px}
table{width:100%;table-layout:fixed;border-collapse:collapse;font-size:.925rem;text-align:left}
caption{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
td,th{border-bottom:1px solid #d5e0e3;padding:.7rem .5rem;overflow-wrap:anywhere;vertical-align:top;line-height:1.45}
thead th{background:#edf5f4}
thead th:first-child{width:38%}
thead th:last-child{width:25%}
tbody th{font-weight:500;white-space:pre-wrap}
td:last-child{font-variant-numeric:tabular-nums}
[role=alert]{color:#932f14}
@media(max-width:680px){
  table,tbody,tr,th,td{display:block}
  thead{position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
  tbody tr{border-top:1px solid #ccdadd;padding:.65rem 0}
  td,th{border:0;padding:.15rem 0}
  tbody th{font-weight:600}
  td:last-child{display:flex;gap:.65rem;flex-wrap:wrap}
}
</style>

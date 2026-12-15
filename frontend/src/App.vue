<script setup lang="ts">
import {nextTick, computed, defineAsyncComponent, ref, reactive, onMounted, onUnmounted, watch} from 'vue'
import {Jobs, type JobRow, type JobChange, type View, type Filter} from './job-overview'
import {targetFields,type DestinationFolder,type DestinationLibrary} from './destination'
import JobDetails from './JobDetails.vue'
import JobHeading from './JobHeading.vue'
import JobToolbar from './JobToolbar.vue'
import Button from 'primevue/button'
import InputText from 'primevue/inputtext'
import Select from 'primevue/select'
import LibraryProgress from './LibraryProgress.vue'
import {ready as selectionReady,selectionRequest,type Mode,type Selection} from './selection-tree'
import TransferLimits from './TransferLimits.vue'
import TransferOverview from './TransferOverview.vue'
import {downloadDetail,failureDetail,reportedCauses,libraryOptions,volume,type ProgressJob,transferLimits,type Limits} from './library-form'

type Grant={side:string,site:string,principal:string,role:string,ready:boolean}
type Job=JobRow & {metadataonly?:string,sampled?:string,metadatabytes?:string,sampledstopped?:string,limits?:Limits,downloadactive?:number,sync?:string,deleted?:string,checkpoint?:string,sourcedrive?:string,file?:string,limit?:string,
 available?:string,selectedbytes?:string,writtenbytes?:string,versioncount?:string,foldercount?:string,
 currentbytes?:string,currentcompatible?:string,compatible?:string,warnings?:string,fieldwarnings?:string,cleaned?:string,
 revisions?:string,differences?:string,mapped?:string,fallback?:string,error?:string,continueRemaining?:boolean,continueStatus?:boolean,unconfirmed?:string,withheldfiles?:string,withheldslots?:string}
const user=ref(''), ready=ref(false), busy=ref(false), error=ref(''), notice=ref('')
function preferences(){try{return window.localStorage}catch{return undefined}}
const listing=reactive(new Jobs<Job>(preferences()))
let identityVersion=0, useInitialLinks=true
const DestinationPicker=defineAsyncComponent(()=>import('./DestinationPicker.vue'))
const LibrarySelection=defineAsyncComponent(()=>import('./LibrarySelection.vue'))
const SelectionProfiles=defineAsyncComponent(()=>import('./SelectionProfiles.vue'))
const signInSide=ref('')
const grants=ref<Grant[]>([])
const source=ref(''),destination=ref(''),file=ref('')
const sources=ref<DestinationLibrary[]>([]),destinations=ref<DestinationLibrary[]>([])
const sourceDrive=ref(''),destDrive=ref('')
const targetTrail=ref<DestinationFolder[]>([]), destinationBusy=ref(false)
const creatingDestination=ref(false)
const target=computed(()=>targetTrail.value.at(-1))
const sourceCount=ref('')
const hints=ref<Pick<ProgressJob,'itemhint'>>({})
function displayProgress(job:Job){
 if(job.scopeformat || job.sourcedrive!==sourceDrive.value || job.itemhint)return job
 return {...job,...hints.value}
}
watch(sourceDrive, async (id, _, invalidate) => {
 sourceCount.value=''
 hints.value={}
 if(!id)return
 let valid=true
 invalidate(()=>{valid=false})
 sourceCount.value='Aantal ophalen…'
 try{
  const data=await api('counts',{source:source.value,destination:destination.value,sourcedrive:id})
  if(!valid)return
  hints.value={itemhint:data.itemhint}
  const format=(value:string)=>Number(value).toLocaleString('nl-BE')
  sourceCount.value=data.itemhint!=null?'SharePoint meldt '+format(data.itemhint)+' items inclusief mappen.':'Geen snelle telling beschikbaar.'
 }catch(e){
  if(!valid)return
  const reason=e as {status:number,message:string,signInSide?:string,operation?:string}
  if([401,403].includes(reason.status))denied(reason.message,reason.signInSide,reason.operation)
  else sourceCount.value='Geen snelle telling beschikbaar.'
 }
})
const copyType=ref('library'),versionMode=ref('history'),documentLimit=ref('')
const capability=ref('')
const selection=ref<Selection|null>(null)
const changesMode=ref<Mode>('current'), profileBusy=ref(false)
const profileBaseline=computed(()=>!!selection.value?.profile && ['current','history'].includes(copyType.value))
const selectionSupported=computed(()=>!!capability.value && (copyType.value==='library'
 || capability.value==='profiles' && copyType.value==='changes'
 || ['direct','profiles'].includes(capability.value) && ['history','current'].includes(copyType.value)))
const scopeReady=computed(()=>!selection.value || selectionSupported.value && !profileBusy.value
 && (!selection.value.profile || capability.value==='profiles') && selectionReady(selection.value,copyType.value,changesMode.value))
watch([sourceDrive,user],()=>{selection.value=null},{flush:'sync'})
watch(destDrive,()=>{targetTrail.value=[]},{flush:'sync'})
watch([destDrive,target],()=>{if(selection.value?.profile)selection.value={rules:selection.value.rules}},{flush:'sync'})
watch(copyType,value=>{if(value==='file')selection.value=null},{flush:'sync'})
function accessChanged(){
 listing.reset()
 identityChanged()
 listing.message='De toegang is gewijzigd. Meld je opnieuw aan.'
}
function denied(message:string,side?:string,operation?:string){
 if(!side && !operation){
  accessChanged()
  return
 }
 reset()
 error.value=message
 signInSide.value=side || ''
}
const syncLabels: Record<string,string>={
 current:'Direct kopiëren · huidige versies',
 changes:'Wijzigingen sinds de vorige kopie',
 history:'Volledige historie in dezelfde bibliotheek'
}
const copyTypes=[...Object.entries(syncLabels).map(([value,label])=>({label,value})),{label:'Bibliotheek met preview',value:'library'},{label:'Eén bestand',value:'file'}]
const revisionModes=[{label:'Alle versies',value:'history'},{label:'Alleen de huidige versie',value:'current'}]
const syncDialog=ref<HTMLDialogElement>()
const syncSummary=ref('')
const syncMessage=ref('')
const syncProblem=ref(false)
const syncPending=ref(false)
const syncFeedback=ref<HTMLElement>()
const latestSync=ref('')
const waitingForJob=ref('')
let retryOverview:ReturnType<typeof setTimeout>|undefined
function clearFollow(){
 clearTimeout(retryOverview)
 waitingForJob.value=''
}
function showCard(id:string){
 const card=document.getElementById('job-'+id)
 if(!card || listing.view!=='jobs')return
 card.focus({preventScroll:true})
 card.scrollIntoView({block:'start'})
}
function followSync(id:string){
 clearFollow()
 waitingForJob.value=id
 let remaining=4
 function retry(){
  if(waitingForJob.value!==id || !remaining--)return
  if(!listing.loading && !document.hidden)void refresh()
  retryOverview=setTimeout(retry,2500)
 }
 retryOverview=setTimeout(retry,1500)
}
watch(()=>listing.rows,rows=>{
 const id=waitingForJob.value
 if(id && rows.some(job=>job.job===id)){
  clearFollow()
  nextTick(()=>{if(latestSync.value===id)showCard(id)})
 }
})
function clearSync(){
 clearFollow()
 latestSync.value=syncMessage.value=''
}
let finishSyncPrompt:((confirmed:boolean)=>void)|undefined
function answerSync(confirmed=false){
 const resolve=finishSyncPrompt
 finishSyncPrompt=undefined
 syncDialog.value?.close()
 syncSummary.value=''
 resolve?.(confirmed)
}
function confirmSync(summary:string){
 const dialog=syncDialog.value
 if(!dialog || dialog.open)throw Error('De bevestiging kon niet worden geopend.')
 syncSummary.value=summary
 dialog.showModal()
 return new Promise<boolean>(resolve=>{finishSyncPrompt=resolve})
}
function identityChanged(){
 answerSync()
 syncPending.value=false
 clearSync()
 identityVersion++
 user.value=''
 capability.value=''
 signInSide.value=''
 reset()
 source.value='';destination.value='';file.value=''
 notice.value='';error.value='';choices.value={}
 initialLimits.value=newJobLimits()
 versionMode.value='history';documentLimit.value='';copyType.value='library'
 busy.value=false
 useInitialLinks=false
}
async function api(action:string, data?:object, signal?:AbortSignal) {
 const version=identityVersion
 const viewer=listing.viewer?.id
 if(data && !viewer)throw Error('Meld je opnieuw aan.')
 const r=await fetch('/api/operator/'+action,data?{method:'POST',signal,cache:'no-store',
  headers:{'Content-Type':'application/json','X-SPMove-Viewer':viewer!},body:JSON.stringify(data)}:{cache:'no-store',signal})
 const result=await r.json().catch(()=>({}))
 if(signal?.aborted)throw new DOMException('Afgebroken','AbortError')
 if(data && version!==identityVersion)throw Error('Je account is gewijzigd.')
 if(!r.ok){
  if(data){
   signInSide.value=result.signInSide || ''
   if(r.status===401 || (r.status===403 && !result.operation && !result.signInSide && !action.startsWith('session/')))accessChanged()
  }
  throw Object.assign(Error(result.message || 'De aanvraag is mislukt.'),{status:r.status,
    operation:result.operation,signInSide:result.signInSide,retryAfter:result.retryAfter,expired:result.expired})
 }
 return result
}
async function refresh(){
 const page=await listing.refresh(api,identityChanged)
 if(!page)return
 user.value=page.viewer.label
 if(page.view==='jobs'){
  const allowed=page.selection || ''
  capability.value=['preview','direct','profiles'].includes(allowed)?allowed:''
 }
 if(page.view==='jobs' && !source.value && page.source && page.destination){
  const saved=new URLSearchParams(useInitialLinks?location.search:'')
  source.value=saved.get('source') || page.source
  destination.value=saved.get('destination') || page.destination
  useInitialLinks=false
 }
}
async function run(fn:()=>Promise<void>){
 if(busy.value)return
 const version=identityVersion
 busy.value=true;error.value='';notice.value=''
 try{await fn()}catch(e){if(version===identityVersion)error.value=(e as Error).message}
 finally{if(version===identityVersion)busy.value=false}
}
function switchView(view:View){
 if(view===listing.view || !listing.switchView(view))return
 clearSync()
 capability.value=''
 error.value='';notice.value=''
 void refresh()
}
function filter(key:Filter,value:string){listing.filter(key,value);void refresh()}
function showArchive(enabled:boolean){listing.archiveFilter(enabled);void refresh()}
function movePage(next:boolean){if(listing.page(next))void refresh()}
async function decide(job:Job, action:JobChange){
 const version=identityVersion
 try{
  const result=await listing.decide(job,action,api,text=>window.confirm(text),()=>crypto.randomUUID())
  if(!result || version!==identityVersion)return
  notice.value=result
 }catch(e){
  if(version===identityVersion)await refresh()
  throw e
 }
 await refresh()
}
function reset(){
 clearSync()
 selection.value=null
 changesMode.value='current'
 profileBusy.value=destinationBusy.value=creatingDestination.value=false
 targetTrail.value=[]
 sources.value=[];destinations.value=[];sourceDrive.value='';destDrive.value='';grants.value=[]
}
async function signIn(){
 const r=await api('session/'+signInSide.value+'/start',{source:source.value,destination:destination.value})
 location.assign(r.url)
}
async function choose(){
 if(creatingDestination.value)return
 reset()
 const pair={source:source.value,destination:destination.value}
 const r=await api('libraries',pair)
 if(source.value!==pair.source || destination.value!==pair.destination)return
 sources.value=r.source;destinations.value=r.destination;grants.value=r.grants;signInSide.value=''
 if(sources.value.length===1)sourceDrive.value=sources.value[0].id
 if(destinations.value.length===1)destDrive.value=destinations.value[0].id
}
async function setupAccess(){
 const r=await api('grants',{source:source.value,destination:destination.value})
 grants.value=r.grants;notice.value='De sitegrants zijn teruggelezen. Uitvoeringstoegang wordt bij indiening gecontroleerd.'
}
function newJobLimits():Limits{return {download:2,upload:10,trustImport:true}}
const initialLimits=ref<Limits>(newJobLimits())
watch([sourceDrive,destDrive,target,copyType,selection,changesMode,initialLimits],()=>{if(!syncPending.value)clearSync()})
async function changeLimits(job:string,values:Limits){
 try{
  const limits=await api('limits',{job,limits:transferLimits(values),revision:values.revision})
  const current=listing.rows.find(row=>row.job===job)
  if(current)current.limits=limits
 }finally{await refresh()}
}
async function showNewJob(){
 if(listing.pages.length>1)listing.switchView('jobs')
 await refresh()
}
async function submit(){
 if(destinationBusy.value || !scopeReady.value || !sourceDrive.value || !destDrive.value || listing.view!=='jobs')return
 const location={source:source.value,destination:destination.value,sourcedrive:sourceDrive.value,
   destdrive:destDrive.value,...targetFields(target.value)}
 const scoped=selectionRequest(selection.value,copyType.value,changesMode.value)
 if(syncLabels[copyType.value]){
  const version=identityVersion
  const names=[sources.value.find(l=>l.id===sourceDrive.value)?.name,destinations.value.find(l=>l.id===destDrive.value)?.name]
  const range=selection.value?'\nAlleen de selectie · '+(selection.value.rules.length===1?'1 expliciete keuze':selection.value.rules.length+' expliciete keuzes'):''
  const active=selection.value?.profile
  const profile=active?'\nProfiel '+active.name+' · revisie '+active.revision+(profileBaseline.value?
    '\nDe eerste inventarisatie leest metadata van de hele bronbibliotheek.':changesMode.value==='history'?' · alle versies':' · huidige versies'):''
  clearSync()
  if(!names.every(Boolean))throw Error('Kies beide bibliotheken opnieuw.')
  const payload={...location,...scoped,sync:copyType.value,limits:transferLimits({...initialLimits.value,sampling:copyType.value==="current"&&initialLimits.value.sampling})}
  const summary=syncLabels[copyType.value]+'\n'+names.join(' → ')+' / '+(target.value?.path || 'Hoofdmap')+(range || '\nHele bibliotheek')+profile
  const verification=payload.limits.trustImport?'Import en metadata · geen inhoudscontrole':payload.limits.sampling?'Steekproef bij nieuwe bestanden':'Volledige inhoudscontrole'
  if(!await confirmSync(summary+'\n'+verification) || version!==identityVersion)return
  syncProblem.value=false
  syncPending.value=true
  syncMessage.value='Synchronisatie wordt aangevraagd…'
  nextTick(()=>syncFeedback.value?.scrollIntoView({block:'nearest'}))
  try{
   const r=await api('sync',payload)
   if(version!==identityVersion)return
   if(typeof r.job!=='string' || !r.job)throw Error('Controleer Mijn opdrachten voordat je opnieuw start.')
   latestSync.value=r.job
   syncMessage.value='Synchronisatie '+r.job+' gestart.'
   followSync(r.job)
  }catch(cause){
   if(version===identityVersion){
    syncProblem.value=true
    syncMessage.value=(cause as Error).message
    nextTick(()=>syncFeedback.value?.scrollIntoView({block:'nearest'}))
   }
   return
  }finally{
   if(version===identityVersion)syncPending.value=false
  }
  await showNewJob()
  return
 }
 if(copyType.value==='library'){
  const options=libraryOptions(versionMode.value,documentLimit.value)
  const r=await api('preview',{...location,...scoped,...options})
  notice.value='Inventarisatie '+r.job+' gestart. Bekijk de preview hieronder voordat je de kopie bevestigt.'
  await showNewJob();return
 }
 const r=await api('submit',{...location,file:file.value})
 notice.value='Opdracht '+r.job+' is ingediend.';file.value='';await showNewJob()
}
async function continueRemaining(job:string){
 if(!window.confirm('Alleen het resterende werk voortzetten? Bestanden zonder bevestigd eindresultaat tellen als mislukt. Afgesloten bestanden worden niet opnieuw aangeboden.'))return
 await api('continue',{job})
 notice.value='De Worker gaat verder vanaf de opgeslagen voortgang.'
 await refresh()
}
async function continueStatus(job:string){
 if(!window.confirm('De bestaande import-ID opnieuw controleren en de opdracht voortzetten? Het pakket wordt niet opnieuw ingediend.'))return
 await api('continue',{job,statusOnly:true})
 notice.value='De Worker controleert de status bij SharePoint. Alleen een bevestigde import mag door naar de eindcontrole.'
 await refresh()
}
const choices=ref<Record<string,string>>({})
function confirmMode(j:Job){
 return choices.value[j.job] || j.versionmode || 'history'
}
function allowed(j:Job){
 if(j.archived)return false
 if(j.scopeformat && (j.scopeformat!=='1' || !capability.value))return false
 return (confirmMode(j)===j.versionmode?j.compatible:j.currentcompatible)==='yes'
}
async function confirm(j:Job){
 if(listing.view!=='jobs' || !listing.rows.includes(j) || !allowed(j))return
 await api('confirm',{job:j.job,mode:confirmMode(j),scopeformat:j.scopeformat || undefined});notice.value='De bevestigde bibliotheekkopie is gestart.'
 await refresh()
}
let timer:ReturnType<typeof setInterval>
function poll(){
 if(!document.hidden && !listing.loading && !listing.pending)void refresh()
}
function leave(){
 listing.active=false
 listing.reset()
 identityChanged()
}
function restored(event:PageTransitionEvent){
 if(event.persisted){listing.active=true;poll()}
}
onMounted(async()=>{
 window.addEventListener('pagehide',leave)
 window.addEventListener('pageshow',restored)
 document.addEventListener('visibilitychange',poll)
 timer=setInterval(poll,15000)
 await refresh()
 ready.value=true
})
onUnmounted(()=>{
 clearInterval(timer)
 window.removeEventListener('pagehide',leave)
 window.removeEventListener('pageshow',restored)
 document.removeEventListener('visibilitychange',poll)
 leave()
})
</script>
<template>
<dialog ref="syncDialog" aria-labelledby="sync-title" aria-describedby="sync-summary sync-warning"
 @cancel.prevent="answerSync()" @close="!syncDialog?.open && answerSync()">
 <h2 id="sync-title">Synchronisatie bevestigen</h2>
 <p id="sync-summary">{{syncSummary}}</p>
 <p id="sync-warning">Je start zonder preview. Alleen ongewijzigde SPMove-kopieën mogen worden vervangen. Deellinks kunnen wijzigen.</p>
 <div class="sync-actions">
  <Button type="button" label="Annuleren" outlined autofocus @click="answerSync()"/>
  <Button type="button" label="Nu starten" @click="answerSync(true)"/>
 </div>
</dialog>
<header><strong>SharePoint-kopie</strong><span v-if="user">{{user}} · <a href="/.auth/logout?post_logout_redirect_uri=/" @click="leave">Afmelden</a></span></header>
<main>
<h1>{{listing.view==='all-jobs'?'Alle opdrachten':'SharePoint kopiëren'}}</h1>
<nav v-if="listing.viewer?.administrator" class="view-switch" aria-label="Opdrachtweergave">
  <button type="button" :aria-pressed="listing.view==='jobs'" :disabled="busy || creatingDestination" @click="switchView('jobs')">Mijn opdrachten</button>
  <button type="button" :aria-pressed="listing.view==='all-jobs'" :disabled="busy || creatingDestination" @click="switchView('all-jobs')">Alle opdrachten</button>
</nav>
<p v-if="!user && listing.message" role="alert">{{listing.message}}</p>
<p v-if="error" role="alert">{{error}}</p><p v-if="notice" role="status">{{notice}}</p>
<Button v-if="signInSide && listing.view==='jobs'" :label="signInSide==='source'?'Aanmelden bij brontenant':'Aanmelden bij doeltenant'" @click="run(signIn)" :disabled="busy"/>
<p v-if="ready && !user">
  <a href="/.auth/login/aad?post_login_redirect_uri=/">Aanmelden met Microsoft</a>
  · <a href="/.auth/logout?post_logout_redirect_uri=/" @click="leave">Afmelden of account wisselen</a>
</p>
<template v-if="user">
<template v-if="source && listing.view==='jobs'">
<form @submit.prevent="run(choose)"><label>Bronlink<InputText required type="url" :disabled="creatingDestination" v-model="source" @update:model-value="reset"/></label><label>Doellink<InputText required type="url" :disabled="creatingDestination" v-model="destination" @update:model-value="reset"/></label><Button type="submit" label="Bibliotheken ophalen" :disabled="busy || creatingDestination"/></form>
<section v-if="grants.some(g=>!g.ready)"><h2>Sitetoegang instellen</h2><p v-for="g in grants" :key="g.side">{{g.site}} · {{g.principal}} · {{g.role}} · {{g.ready?'Aanwezig':'Ontbreekt'}}</p><Button label="Ontbrekende sitegrants toestaan" @click="run(setupAccess)" :disabled="busy"/></section>
<form v-if="sources.length" @submit.prevent="run(submit)">
 <label>Wat wil je kopiëren?<Select v-model="copyType" :options="copyTypes" optionLabel="label" optionValue="value"/></label>
 <label>Bronbibliotheek<Select v-model="sourceDrive" :options="sources" optionLabel="name" optionValue="id"/></label>
 <small v-if="sourceCount && !selection" aria-live="polite">{{sourceCount}}</small>
 <DestinationPicker v-model:drive="destDrive" v-model:libraries="destinations" v-model:trail="targetTrail"
   :api="api" :source="source" :destination="destination" :disabled="busy || profileBusy"
   @pending="destinationBusy=$event" @writing="creatingDestination=$event" @denied="denied"/>
 <fieldset v-if="sourceDrive && copyType!=='file' && (selectionSupported || selection)" :disabled="busy">
  <legend>Bereik van de kopie</legend>
  <label class="mode"><input type="radio" name="scope" :checked="!selection" @change="selection=null"/>Hele bibliotheek</label>
  <label class="mode"><input type="radio" name="scope" :checked="!!selection" :disabled="!selectionSupported"
    @change="selection={rules:[]}"/>Bestanden en mappen selecteren</label>
  <SelectionProfiles :api="api" v-if="selection && capability==='profiles' && destDrive"
    :key="JSON.stringify([user,source,destination,sourceDrive,destDrive,target?.id,target?.path])"
    v-model="selection" :source="source" :destination="destination" :sourcedrive="sourceDrive" :destdrive="destDrive"
    :target="target" :disabled="busy || destinationBusy" @pending="profileBusy=$event" @denied="denied"/>
  <small v-else-if="selection && capability==='profiles'">Kies een doelbibliotheek om profielen te gebruiken.</small>
  <p v-else-if="selection?.profile" role="alert">Profielen zijn momenteel niet beschikbaar.</p>
  <LibrarySelection :api="api" v-if="selection && selectionSupported" :key="JSON.stringify([user,source,destination,sourceDrive])"
    v-model="selection" :source="source" :destination="destination" :sourcedrive="sourceDrive"
    :name="sources.find(l=>l.id===sourceDrive)?.name || 'Bronbibliotheek'" :disabled="busy || profileBusy" @denied="denied"/>
  <p v-else-if="selection" role="alert">Deze kopie kan je selectie nu niet gebruiken. Kies een andere kopieermethode.</p>
 </fieldset>
 <template v-if="copyType==='library'">
  <label>Te inventariseren versies<Select v-model="versionMode" :options="revisionModes" optionLabel="label" optionValue="value"/></label>
  <small v-if="versionMode==='history'">Bij de start kun je nog kiezen om alleen de huidige versies te kopiëren.</small>
  <label>Maximum aantal documenten<InputText type="number" min="1" step="1" v-model="documentLimit" :placeholder="selection?'Hele selectie':'Alle documenten'"/></label>
  <small v-if="selection">De limiet geldt binnen je selectie. Laat het veld leeg om ook geselecteerde lege mappen te kopiëren.</small>
  <p>De mapstructuur blijft behouden. Nieuwe bestanden worden gekopieerd. Bestaande bestanden worden alleen bij bewezen gelijkheid overgeslagen. Andere bestaande bestanden blijven behouden en tellen als conflict.</p>
 </template>
 <div v-else-if="syncLabels[copyType]">
  <template v-if="copyType==='changes' && selection">
   <label>Versies van de directe profielkopie<Select v-model="changesMode" aria-label="Versies van de directe profielkopie" :options="revisionModes" optionLabel="label" optionValue="value"/></label>
   <p v-if="!selection.profile">Open een opgeslagen profiel of sla de selectie op om wijzigingen te volgen.</p>
   <p v-else-if="!selection.profile.eligible.includes(changesMode)">
    Voor deze versiekeuze ontbreekt een geslaagde directe profielkopie. Open het profiel opnieuw na een geslaagde kopie.
    <Button label="Directe profielkopie kiezen" type="button" size="small" outlined @click="copyType=changesMode"/>
   </p>
   <p v-else>Gebruik het wijzigingspunt van dit profiel en deze versiekeuze. Verwijderde of verplaatste bronbestanden blijven op het doel staan.</p>
  </template>
  <p v-else-if="copyType==='current' && !profileBaseline">Kopieer per groep de huidige bestanden, zonder voorafgaande volledige inventarisatie.</p>
  <p v-else-if="copyType==='changes'">Gebruik het laatste geslaagde wijzigingspunt voor deze bron en doellocatie. Verwijderde bronbestanden blijven op het doel staan.</p>
  <p v-else-if="selection && copyType==='history'">Kopieer alle versies binnen je selectie. Fouten en conflicten uit je laatste afgeronde directe kopie met dezelfde selectie en doellocatie blijven uitgesloten.</p>
  <p v-else-if="!selection">Lees de volledige bron opnieuw en vervang waar nodig eerder geverifieerde kopieën door alle actuele bronversies in dezelfde doelbibliotheek. Fouten en conflicten uit je laatste afgeronde volledige kopie voor deze bron en doellocatie blijven uitgesloten.</p>
  <p v-if="profileBaseline">Voor een nieuw wijzigingspunt leest deze kopie metadata van de hele bronbibliotheek. Dat kan tijd kosten. Alleen bestanden en mappen binnen je selectie worden gekopieerd.</p>
  <p v-else-if="selection && copyType!=='changes'">Een eenmalige selectie bewaart geen wijzigingspunt.</p>
  <TransferLimits :allowSampling="copyType==='current'" :value="initialLimits"  @change="initialLimits=$event"/>
  <p>Onafhankelijk gewijzigde en onbekende doelbestanden blijven behouden. Vervanging kan deellinks wijzigen.</p>
 </div>
 <label v-else>Bestandsnaam of pad binnen de bronbibliotheek<InputText required v-model="file"/></label>
 <p v-if="destinationBusy" role="status">Rond eerst de keuze van de bestemming af. Kies bij een geopende map ‘Deze map kiezen’ of ‘Annuleren’.</p>
 <Button type="submit" :loading="syncPending" :label="syncLabels[copyType]?'Synchronisatie starten':copyType==='library'?'Bibliotheek inventariseren':'Bestand kopiëren'" :disabled="busy || destinationBusy || !scopeReady || grants.some(g=>!g.ready) || !sourceDrive || !destDrive || (copyType==='file' && !file.trim())"/>
 <div ref="syncFeedback" v-if="syncMessage" class="sync-feedback" :role="syncProblem?'alert':'status'">
  {{syncMessage}}
  <span v-if="waitingForJob">De opdracht is ontvangen. De voortgang verschijnt hier automatisch.</span>
  <Button v-else-if="latestSync && listing.rows.some(j=>j.job===latestSync)" type="button" label="Voortgang bekijken" text size="small" @click="showCard(latestSync)"/>
 </div>
</form>
</template>
<section :aria-label="listing.view==='jobs'?'Mijn opdrachten':'Alle opdrachten'">
<h2 v-if="listing.view==='jobs'">Mijn opdrachten</h2>
<JobToolbar :administrative="listing.view==='all-jobs'" :archived="listing.archived" :busy="busy" :loading="listing.loading"
 :total="listing.total" :page="listing.pages.length" :next="!!listing.nextPage" :checked="listing.checked" :message="listing.message"
 :filters="listing.filters" :options="listing.options" @filter="filter" @archived="showArchive" @page="movePage" @refresh="refresh"/>
<article v-for="j in listing.rows" :key="j.job" :id="'job-'+j.job" tabindex="-1">
 <strong v-if="latestSync===j.job" class="started">Synchronisatie gestart</strong>
 <JobHeading :job="j" :administrative="listing.view==='all-jobs'" :busy="busy" :checked="listing.checked"
   @decide="action=>run(()=>decide(j,action))"/>
 <JobDetails :key="[listing.viewer?.id,listing.view,j.job].join('/')" :job="j" :api="api">
 <template v-if="j.kind==='library'">
  <strong v-if="j.scopeformat">Geselecteerde bestanden en mappen</strong>
  <p v-if="j.sync">{{syncLabels[j.sync]}} · {{j.scannedfolders || 0}} mappen · {{j.deleted || 0}} {{j.scopeformat?'verwijderd of buiten de selectie geplaatst':'verwijderingen aan de bron'}}</p>
  <p v-if="j.checkpoint==='retained'" role="alert">Wijzigingspunt niet bijgewerkt. Controleer conflicten en fouten.<span v-if="j.scopeformat"> Controleer ook de profielrevisie.</span></p>
  <p v-if="j.checkpoint==='saved'">Wijzigingspunt opgeslagen.</p>
  <p v-if="j.error==='FullSyncRequired'||j.error==='DeltaExpiredFullSyncRequired'||j.error==='SelectionBaselineRequired'">{{j.scopeformat?'Start een nieuwe directe kopie van dit selectieprofiel met dezelfde versiekeuze.':'Start een volledige ronde voor een nieuw wijzigingspunt.'}}</p>
  <p v-if="j.error==='SelectionReviewRequired'">Controleer de bronpaden en je keuzes opnieuw. Een bestand of map is gewijzigd, verplaatst of ontoegankelijk.</p>
  <p v-if="['UnsupportedSelection','InvalidSelection','SelectionUnavailable'].includes(j.error || '')">De vastgelegde selectie kan niet veilig worden gelezen. Laat de opdracht controleren voordat je verdergaat.</p>
  <p>{{j.versionmode==='current'?'Alleen de huidige versie':'Alle versies'}} · {{j.limit?'maximaal '+j.limit+' documenten':j.scopeformat?'binnen de selectie':'alle documenten'}}</p>
  <LibraryProgress :job="displayProgress(j)" :checked="listing.checked" />
  <template v-if="j.continueStatus">
   <p role="alert">De statuscontrole van een import is onderbroken. De Worker controleert eerst de oorspronkelijke opdracht en doelbibliotheek.</p>
   <Button type="button" label="Importstatus controleren en doorgaan" :disabled="busy" @click="run(()=>continueStatus(j.job))"/>
  </template>
  <template v-if="j.continueRemaining">
   <p role="alert">Een pakket mist een bevestigd eindresultaat. De Worker controleert eerst het pakket en de reservering van de doelbibliotheek.</p>
   <Button type="button" label="Resterend werk voortzetten" :disabled="busy" @click="run(()=>continueRemaining(j.job))"/>
  </template>
  <p v-if="Number(j.unconfirmed)">Zonder bevestigd eindresultaat in het afgesloten pakket · {{j.unconfirmed}}. Deze bestanden worden niet opnieuw aangeboden.</p>
  <p v-if="Number(j.withheldfiles)" role="status">SharePoint kon de importstatus van {{j.withheldfiles}} bestanden niet bevestigen. Ze blijven ongepubliceerd en tellen mee als mislukt. Gereserveerde importplaatsen · {{j.withheldslots}}.</p>
  <p v-if="j.versioncount!=null && j.phase!=='preview'">{{j.selected}} van {{j.available}} documenten · {{j.foldercount}} mappen · {{j.versioncount}} versies · geselecteerd {{volume(j.selectedbytes)}}</p>

  <p v-if="j.created!==undefined && j.created!==null">Aangemaakt {{j.created}} · Bijgewerkt {{j.updated}} · Overgeslagen {{j.skipped}} · Conflicten {{j.conflicted}} · Mislukt {{j.failed}} · Geschreven {{volume(j.writtenbytes)}}</p>
  <p v-if="!j.limits && downloadDetail(j)">{{downloadDetail(j)}}</p>
  <template v-if="j.limits">
   <TransferOverview :job="j" :limits="j.limits"/>
   <TransferLimits v-if="listing.view==='jobs'" :allowSampling="j.sync==='current' && j.sampledstopped!=='yes'" :value="j.limits"  :save="values=>changeLimits(j.job,values)"/>
  </template>
  <p v-if="j.sampledstopped==='yes' && j.limits && !j.limits.trustImport" role="alert">Steekproef gestopt na een afwijking. Nieuwe pakketten krijgen volledige controle.</p>
  <p v-if="j.limits?.trustImport">SharePoint bevestigt de import.<template v-if="j.fileLog"> Afwijkingen in de metadata staan in het bestandslogboek.</template></p>
  <p v-if="j.limits?.trustImport || j.limits?.sampling || Number(j.metadataonly) || Number(j.sampled) || Number(j.reported)">Gekopieerd · SHA-256 gecontroleerd {{Number(j.created||0)+Number(j.updated||0)-Number(j.metadataonly||0)-Number(j.reported||0)}} (waarvan {{j.sampled||0}} steekproeven) · alleen metadata gecontroleerd {{j.metadataonly||0}} ({{volume(j.metadatabytes)}})<template v-if="Number(j.reported)"> · bevestigd met afwijking {{j.reported}}</template></p>
  <details v-if="reportedCauses(j).length">
   <summary>Laatst gemelde oorzaken van fouten en conflicten</summary>
   <ul><li v-for="reason in reportedCauses(j)" :key="reason">{{reason}}</li></ul>
   <p>Deze meldingen horen bij de laatste groep met fouten of conflicten. De aantallen gelden voor de hele opdracht.</p>
  </details>
  <p v-if="failureDetail(j)">{{failureDetail(j)}}</p>
  <p v-if="Number(j.previouslyclosed)">Van de fouten en conflicten zijn er {{j.previouslyclosed}} overgenomen uit de vorige kopie. Deze bestanden zijn niet opnieuw aangeboden.</p>
  <details v-if="Number(j.warnings)">
   <summary>{{j.warnings}} waarschuwingen<span v-if="Number(j.fieldwarnings)"> · {{j.fieldwarnings}} over mapvelden</span></summary>
   <p>Een map kan meerdere waarschuwingen geven. Mislukte documenten worden apart geteld. Details staan in het private opdrachtlog.</p>
  </details>
  <p v-if="j.phase==='preview' && (listing.view==='all-jobs' || j.archived)">{{j.selected}} documenten · {{j.foldercount}} mappen · {{j.versioncount}} versies · geselecteerd {{volume(j.selectedbytes)}}</p>
  <template v-if="j.phase==='preview' && !j.archived && listing.view==='jobs'">
   <p>{{j.selected}} documenten · {{j.foldercount}} mappen</p>
   <fieldset v-if="j.versionmode==='history' && j.currentbytes!=null" :disabled="busy">
    <legend>Welke versies wil je kopiëren?</legend>
    <label v-for="mode in revisionModes" :key="mode.value" class="mode">
     <input type="radio" :name="'mode-'+j.job" :checked="confirmMode(j)===mode.value" @change="choices[j.job]=mode.value"/>
     {{mode.label}} · {{mode.value==='history'?j.versioncount:j.selected}} versies · {{volume(mode.value==='history'?j.selectedbytes:j.currentbytes)}}
    </label>
    <small v-if="confirmMode(j)==='current'">Oudere versies kunnen later niet veilig aan deze kopieën worden toegevoegd.</small>
   </fieldset>
   <p v-else>{{j.versioncount}} versies · {{volume(j.selectedbytes)}}</p>
   <p v-if="j.scopeformat && (!capability || j.scopeformat!=='1')" role="alert">Kopiëren met deze selectie is momenteel niet beschikbaar.</p>
   <p v-else-if="!allowed(j)" role="alert">De versie-instellingen van de doelbibliotheek zijn niet geschikt. Deze kopie kan niet worden gestart.</p>
   <p v-else>Deze preview wijzigt niets in SharePoint. Controleer de bibliotheken en selectie voordat je start.</p>
   <Button label="Deze bibliotheekkopie starten" :disabled="busy || !allowed(j)" @click="run(()=>confirm(j))"/>
  </template>
  <p v-if="['completed','failed','indeterminate'].includes(j.phase)">Tijdelijke opslag · {{j.cleaned==='yes'?'opgeruimd':'opruiming gepland. Bij fouten geldt zeven dagen bewaartijd'}}.</p>
 </template>
 <template v-else><p v-if="j.revisions">{{j.revisions}} versies gecontroleerd · {{j.differences}} afwijkingen</p><p v-if="j.mapped">Gemapte auteur · {{j.mapped}}</p><p v-if="j.fallback">Indiener als auteur · {{j.fallback}}</p></template>
 <p v-if="j.error==='DestinationFolderChanged'" role="alert">De oorspronkelijke doelmap kan niet meer worden bevestigd. Controleer het pad en kies de map opnieuw voor een nieuwe opdracht.</p>
 <p v-else-if="j.error">{{j.error}}</p>
 </JobDetails>
</article></section>
</template></main></template>
<style>
.sync-feedback{margin-top:.7rem;overflow-wrap:anywhere}
.sync-feedback span,.started{display:block;color:#046447;margin:.35rem 0}
article:focus{outline:2px solid #047857;scroll-margin-top:1rem}
dialog{width:min(30rem,calc(100% - 2rem));border:1px solid #d3dee0;border-radius:.7rem;padding:1.4rem;color:#18323c;overflow-wrap:anywhere}
dialog::backdrop{background:#102e3a80}
dialog h2{margin:0;font-size:1.3rem}
#sync-summary{white-space:pre-line;font-weight:600;background:#eff8f5;padding:.75rem;border-radius:.4rem}
.sync-actions{display:flex;flex-wrap:wrap;justify-content:flex-end;gap:.6rem}
.view-switch{display:flex;flex-wrap:wrap;gap:.45rem;margin-bottom:1.2rem;border-bottom:1px solid #ccdadd}
.view-switch button{cursor:pointer;color:#395868;font:inherit;font-weight:600;background:transparent;border:0;border-bottom:3px solid transparent;padding:.65rem .8rem}
.view-switch button[aria-pressed=true]{border-color:#047857;color:#046447}
header{gap:1rem;flex-wrap:wrap}
article,header,section{overflow-wrap:anywhere}
fieldset{border:1px solid #d3dee0;border-radius:.5rem}.mode{display:flex;align-items:center;gap:.5rem;margin:.5rem 0}.mode input{accent-color:#047857}
*{box-sizing:border-box}body{margin:0;background:#f4f6f7;color:#18323c;font:16px/1.5 'Segoe UI',sans-serif}header,main{padding:1.2rem max(5vw,1.2rem)}header{display:flex;justify-content:space-between;align-items:center;background:#173944;color:white}header a{color:white}main{max-width:980px;margin:2rem auto}h1{font-size:clamp(2rem,4vw,3rem);margin:.5rem 0 1.5rem}form,article{padding:1.25rem;background:white;border:1px solid #d3dee0;border-radius:.5rem;margin:1rem 0}label{display:grid;gap:.3rem;margin-bottom:.8rem}section{margin-top:2rem}small{display:block;color:#546a75;overflow-wrap:anywhere}[role=alert]{color:#8e322d}
</style>

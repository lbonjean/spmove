<script setup lang="ts">
import {computed,defineAsyncComponent,ref,onMounted,onUnmounted,watch} from 'vue'
import Button from 'primevue/button'
import InputText from 'primevue/inputtext'
import Select from 'primevue/select'
import LibraryProgress from './LibraryProgress.vue'
import {ready as selectionReady,selectionRequest,type Mode,type Selection} from './selection-tree'
import TransferLimits from './TransferLimits.vue'
import TransferOverview from './TransferOverview.vue'
import {downloadDetail,failureDetail,reportedCauses,libraryOptions,volume,type ProgressJob,transferLimits,type Limits} from './library-form'

type Library={id:string,name:string}
type Grant={side:string,site:string,principal:string,role:string,ready:boolean}
type Job=ProgressJob & {job:string,metadataonly?:string,sampled?:string,metadatabytes?:string,sampledstopped?:string,limits?:Limits,downloadactive?:number,sync?:string,deleted?:string,checkpoint?:string,sourcedrive?:string,file:string,kind?:string,sourcename?:string,destname?:string,versionmode?:string,limit?:string,
 available?:string,selectedbytes?:string,writtenbytes?:string,versioncount?:string,foldercount?:string,
 currentbytes?:string,currentcompatible?:string,compatible?:string,warnings?:string,fieldwarnings?:string,cleaned?:string,
 revisions?:string,differences?:string,mapped?:string,fallback?:string,error?:string,continueRemaining?:boolean,continueStatus?:boolean,unconfirmed?:string,withheldfiles?:string,withheldslots?:string}
const user=ref(''), ready=ref(false), busy=ref(false), error=ref(''), notice=ref('')
const LibrarySelection=defineAsyncComponent(()=>import('./LibrarySelection.vue'))
const SelectionProfiles=defineAsyncComponent(()=>import('./SelectionProfiles.vue'))
const statusError=ref(''), checked=ref(0)
let refreshId=0, lastShown=0
const signInSide=ref('')
const grants=ref<Grant[]>([])
const source=ref(''),destination=ref(''),file=ref('')
const sources=ref<Library[]>([]),destinations=ref<Library[]>([])
const sourceDrive=ref(''),destDrive=ref(''),jobs=ref<Job[]>([])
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
  const response=await fetch('/api/operator/counts',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({source:source.value,destination:destination.value,sourcedrive:id})})
  const data=response.ok?await response.json():{}
  if(!valid)return
  hints.value={itemhint:data.itemhint}
  const format=(value:string)=>Number(value).toLocaleString('nl-BE')
  sourceCount.value=data.itemhint!=null?'SharePoint meldt '+format(data.itemhint)+' items inclusief mappen.':'Geen snelle telling beschikbaar.'
 }catch{if(valid)sourceCount.value='Geen snelle telling beschikbaar.'}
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
watch(destDrive,()=>{if(selection.value?.profile)selection.value={rules:selection.value.rules}},{flush:'sync'})
watch(copyType,value=>{if(value==='file')selection.value=null},{flush:'sync'})
function denied(message:string,side?:string){
 reset()
 error.value=message
 signInSide.value=side || ''
}
const syncLabels: Record<string,string>={
 current:'Direct kopiëren · huidige versies',
 changes:'Wijzigingen sinds de vorige kopie',
 history:'Volledige historie in dezelfde bibliotheek'
}
const copyTypes=[...Object.entries(syncLabels).map(([value,label])=>({label,value})),{label:'Bibliotheek met preview',value:'library'},{label:'Eén bestand (PoC)',value:'file'}]
const revisionModes=[{label:'Alle versies',value:'history'},{label:'Alleen de huidige versie',value:'current'}]
const labels:Record<string,string>={cancelled:'Inventarisatie afgebroken',cancelling:'Inventarisatie wordt afgebroken','inventory-requested':'Inventarisatie aangevraagd',inventorying:'Bezig met inventariseren',preview:'Preview gereed',completed:'Afgerond',requested:'Aangevraagd',preparing:'In uitvoering',dispatching:'Import wordt gecontroleerd',submitted:'In verwerking',verified:'Gecontroleerd',mismatch:'Afwijkingen gevonden',failed:'Mislukt',indeterminate:'Handmatige controle nodig'}
labels['selection-blocked']='Selectie geblokkeerd'
async function api(action:string, data?:object) {
 const r=await fetch('/api/operator/'+action,data?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}:{})
 const result=await r.json().catch(()=>({}))
 if(!r.ok){signInSide.value=result.signInSide || '';throw Error(result.message || 'De aanvraag is mislukt.')}
 return result
}
async function refresh(first=false){
 const id=++refreshId
 const r=await api('jobs').catch(e=>{if(id>lastShown)throw e})
 if(id<=lastShown)return
 lastShown=id
 capability.value=['preview','direct','profiles'].includes(r.selection)?r.selection:''
 const rank=(j:Job)=>['inventory-requested','inventorying','requested','preparing','submitted','dispatching'].includes(j.phase)?0:j.phase==='preview'?1:2
 jobs.value=r.jobs.sort((a:Job,b:Job)=>rank(a)-rank(b)||(b.lastchange||'').localeCompare(a.lastchange||''))
 checked.value=Date.now()
 statusError.value=''
 if(first && !source.value){const saved=new URLSearchParams(location.search);source.value=saved.get('source') || r.source; destination.value=saved.get('destination') || r.destination}
}
async function run(fn:()=>Promise<void>){
 busy.value=true;error.value='';notice.value=''
 try{await fn()}catch(e){error.value=(e as Error).message}finally{busy.value=false}
}
function reset(){sources.value=[];destinations.value=[];sourceDrive.value='';destDrive.value='';grants.value=[]}
async function signIn(){
 const r=await api('session/'+signInSide.value+'/start',{source:source.value,destination:destination.value})
 location.assign(r.url)
}
async function choose(){
 reset()
 const r=await api('libraries',{source:source.value,destination:destination.value})
 sources.value=r.source;destinations.value=r.destination;grants.value=r.grants;signInSide.value=''
 if(sources.value.length===1)sourceDrive.value=sources.value[0].id
 if(destinations.value.length===1)destDrive.value=destinations.value[0].id
}
async function setupAccess(){
 const r=await api('grants',{source:source.value,destination:destination.value})
 grants.value=r.grants;notice.value='De sitegrants zijn teruggelezen. Uitvoeringstoegang wordt bij indiening gecontroleerd.'
}
const initialLimits=ref<Limits>({download:2,upload:10})
async function changeLimits(job:string,values:Limits){
 try{
  const limits=await api('limits',{job,limits:transferLimits(values),revision:values.revision})
  const current=jobs.value.find(row=>row.job===job)
  if(current)current.limits=limits
 }finally{await refresh().catch(e=>{statusError.value=e.message})}
}
async function submit(){
 if(!scopeReady.value || !sourceDrive.value || !destDrive.value)return
 const scoped=selectionRequest(selection.value,copyType.value,changesMode.value)
 if(syncLabels[copyType.value]){
  const names=[sources.value.find(l=>l.id===sourceDrive.value)?.name,destinations.value.find(l=>l.id===destDrive.value)?.name]
  const range=selection.value?'\nAlleen de selectie · '+(selection.value.rules.length===1?'1 expliciete keuze':selection.value.rules.length+' expliciete keuzes'):''
  const active=selection.value?.profile
  const profile=active?'\nProfiel '+active.name+' · revisie '+active.revision+(profileBaseline.value?
    '\nDe eerste inventarisatie leest metadata van de hele bronbibliotheek.':changesMode.value==='history'?' · alle versies':' · huidige versies'):''
  if(!names.every(Boolean) || !window.confirm(syncLabels[copyType.value]+'\n'+names.join(' → ')+range+profile+'\nStart nu zonder preview? Alleen ongewijzigde SPMove-kopieën mogen worden vervangen. Deellinks kunnen wijzigen.'))return
  const r=await api('sync',{source:source.value,destination:destination.value,sourcedrive:sourceDrive.value,destdrive:destDrive.value,...scoped,sync:copyType.value,limits:transferLimits({...initialLimits.value,sampling:copyType.value==="current"&&initialLimits.value.sampling})})
  notice.value='Synchronisatie '+r.job+' gestart.'
  await refresh()
  return
 }
 if(copyType.value==='library'){
  const options=libraryOptions(versionMode.value,documentLimit.value)
  const r=await api('preview',{source:source.value,destination:destination.value,sourcedrive:sourceDrive.value,destdrive:destDrive.value,...scoped,...options})
  notice.value='Inventarisatie '+r.job+' gestart. Bekijk de preview hieronder voordat je de kopie bevestigt.'
  await refresh().catch(e=>{statusError.value=e.message});return
 }
 const r=await api('submit',{source:source.value,destination:destination.value,sourcedrive:sourceDrive.value,destdrive:destDrive.value,file:file.value})
 notice.value='Opdracht '+r.job+' is ingediend.';file.value='';await refresh().catch(e=>{statusError.value=e.message})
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
async function cancelInventory(job:string){
 if(!window.confirm('Inventarisatie afbreken? Je moet daarna opnieuw inventariseren. Er worden geen documenten gekopieerd.'))return
 await api('cancel',{job})
 notice.value='Stopverzoek ontvangen. De Worker rondt de lopende aanvraag af.'
 await refresh().catch(e=>{statusError.value=e.message})
}
const choices=ref<Record<string,string>>({})
function confirmMode(j:Job){
 return choices.value[j.job] || j.versionmode || 'history'
}
function allowed(j:Job){
 if(j.scopeformat && (j.scopeformat!=='1' || !capability.value))return false
 return (confirmMode(j)===j.versionmode?j.compatible:j.currentcompatible)==='yes'
}
async function confirm(j:Job){
 await api('confirm',{job:j.job,mode:confirmMode(j),scopeformat:j.scopeformat || undefined});notice.value='De bevestigde bibliotheekkopie is gestart.'
 await refresh().catch(e=>{statusError.value=e.message})
}
let timer:ReturnType<typeof setInterval>
onMounted(async()=>{await run(async()=>{
 const r=await fetch('/.auth/me');user.value=(await r.json()).clientPrincipal?.userDetails || ''
 if(user.value){
  timer=setInterval(()=>refresh(!checked.value).catch(e=>{statusError.value=e.message}),15000)
  await refresh(true).catch(e=>{statusError.value=e.message})
 }
});ready.value=true})
onUnmounted(()=>clearInterval(timer))
</script>
<template>
<header><strong>SharePoint-kopie</strong><span v-if="user">{{user}} · <a href="/.auth/logout">Afmelden</a></span></header>
<main><h1>SharePoint kopiëren</h1>
<p v-if="error" role="alert">{{error}}</p><p v-if="notice" role="status">{{notice}}</p>
<Button v-if="signInSide" :label="signInSide==='source'?'Aanmelden bij brontenant':'Aanmelden bij doeltenant'" @click="run(signIn)" :disabled="busy"/>
<a v-if="ready && !user" href="/.auth/login/aad?post_login_redirect_uri=/">Aanmelden met Microsoft</a>
<template v-if="user">
<p v-if="!source && statusError" role="alert">{{statusError}}</p>
<template v-if="source">
<form @submit.prevent="run(choose)"><label>Bronlink<InputText required type="url" v-model="source" @update:model-value="reset"/></label><label>Doellink<InputText required type="url" v-model="destination" @update:model-value="reset"/></label><Button type="submit" label="Bibliotheken ophalen" :disabled="busy"/></form>
<section v-if="grants.some(g=>!g.ready)"><h2>Sitetoegang instellen</h2><p v-for="g in grants" :key="g.side">{{g.site}} · {{g.principal}} · {{g.role}} · {{g.ready?'Aanwezig':'Ontbreekt'}}</p><Button label="Ontbrekende sitegrants toestaan" @click="run(setupAccess)" :disabled="busy"/></section>
<form v-if="sources.length && destinations.length" @submit.prevent="run(submit)">
 <label>Wat wil je kopiëren?<Select v-model="copyType" :options="copyTypes" optionLabel="label" optionValue="value"/></label>
 <label>Bronbibliotheek<Select v-model="sourceDrive" :options="sources" optionLabel="name" optionValue="id"/></label>
 <small v-if="sourceCount && !selection" aria-live="polite">{{sourceCount}}</small>
 <label>Doelbibliotheek<Select v-model="destDrive" :options="destinations" optionLabel="name" optionValue="id"/></label>
 <fieldset v-if="sourceDrive && copyType!=='file' && (selectionSupported || selection)" :disabled="busy">
  <legend>Bereik van de kopie</legend>
  <label class="mode"><input type="radio" name="scope" :checked="!selection" @change="selection=null"/>Hele bibliotheek</label>
  <label class="mode"><input type="radio" name="scope" :checked="!!selection" :disabled="!selectionSupported"
    @change="selection={rules:[]}"/>Bestanden en mappen selecteren</label>
  <SelectionProfiles v-if="selection && capability==='profiles' && destDrive"
    :key="JSON.stringify([user,source,destination,sourceDrive,destDrive])"
    v-model="selection" :source="source" :destination="destination" :sourcedrive="sourceDrive" :destdrive="destDrive"
    :disabled="busy" @pending="profileBusy=$event" @denied="denied"/>
  <small v-else-if="selection && capability==='profiles'">Kies een doelbibliotheek om profielen te gebruiken.</small>
  <p v-else-if="selection?.profile" role="alert">Profielen zijn momenteel niet beschikbaar.</p>
  <LibrarySelection v-if="selection && selectionSupported" :key="JSON.stringify([user,source,destination,sourceDrive])"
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
  <p v-else-if="copyType==='changes'">Gebruik het laatste geslaagde wijzigingspunt van dit bibliotheekpaar. Verwijderde bronbestanden blijven op het doel staan.</p>
  <p v-else-if="selection && copyType==='history'">Kopieer alle versies binnen je selectie. Fouten en conflicten uit je laatste afgeronde directe kopie met dezelfde selectie en bibliotheken blijven uitgesloten.</p>
  <p v-else-if="!selection">Lees de volledige bron opnieuw en vervang waar nodig eerder geverifieerde kopieën door alle actuele bronversies in dezelfde doelbibliotheek. Fouten en conflicten uit je laatste afgeronde volledige kopie van dit bibliotheekpaar blijven uitgesloten.</p>
  <p v-if="profileBaseline">Voor een nieuw wijzigingspunt leest deze kopie metadata van de hele bronbibliotheek. Dat kan tijd kosten. Alleen bestanden en mappen binnen je selectie worden gekopieerd.</p>
  <p v-else-if="selection && copyType!=='changes'">Een eenmalige selectie bewaart geen wijzigingspunt.</p>
  <TransferLimits :allowSampling="copyType==='current'" :value="initialLimits"  @change="initialLimits=$event"/>
  <p>Onafhankelijk gewijzigde en onbekende doelbestanden blijven behouden. Vervanging kan deellinks wijzigen.</p>
 </div>
 <label v-else>Bestandsnaam of pad binnen de bronbibliotheek<InputText required v-model="file"/></label>
 <Button type="submit" :label="syncLabels[copyType]?'Synchronisatie starten':copyType==='library'?'Bibliotheek inventariseren':'Bestand kopiëren'" :disabled="busy || !scopeReady || grants.some(g=>!g.ready) || !sourceDrive || !destDrive || (copyType==='file' && !file.trim())"/>
</form>
<section><h2>Mijn opdrachten</h2>
<small v-if="checked">Gecontroleerd om {{new Date(checked).toLocaleTimeString('nl-BE')}} · automatische controle elke 15 seconden</small><p v-if="statusError" role="alert">Status ophalen mislukt. {{statusError}} De ingediende opdracht loopt verder.</p><p v-if="!jobs.length && !statusError">Je hebt nog geen kopieopdrachten ingediend.</p>
<article v-for="j in jobs" :key="j.job">
 <strong>{{j.kind==='library'?j.sourcename+' → '+j.destname:j.file}}</strong> · {{labels[j.phase] || j.phase}}<small>{{j.job}}</small>
 <template v-if="j.kind==='library'">
  <strong v-if="j.scopeformat">Geselecteerde bestanden en mappen</strong>
  <p v-if="j.sync">{{syncLabels[j.sync]}} · {{j.scannedfolders || 0}} mappen · {{j.deleted || 0}} {{j.scopeformat?'verwijderd of buiten de selectie geplaatst':'verwijderingen aan de bron'}}</p>
  <p v-if="j.checkpoint==='retained'" role="alert">Wijzigingspunt niet bijgewerkt. Controleer conflicten en fouten.<span v-if="j.scopeformat"> Controleer ook de profielrevisie.</span></p>
  <p v-if="j.checkpoint==='saved'">Wijzigingspunt opgeslagen.</p>
  <p v-if="j.error==='FullSyncRequired'||j.error==='DeltaExpiredFullSyncRequired'||j.error==='SelectionBaselineRequired'">{{j.scopeformat?'Start een nieuwe directe kopie van dit selectieprofiel met dezelfde versiekeuze.':'Start een volledige ronde voor een nieuw wijzigingspunt.'}}</p>
  <p v-if="j.error==='SelectionReviewRequired'">Controleer de bronpaden en je keuzes opnieuw. Een bestand of map is gewijzigd, verplaatst of ontoegankelijk.</p>
  <p v-if="['UnsupportedSelection','InvalidSelection','SelectionUnavailable'].includes(j.error || '')">De vastgelegde selectie kan niet veilig worden gelezen. Laat de opdracht controleren voordat je verdergaat.</p>
  <p>{{j.versionmode==='current'?'Alleen de huidige versie':'Alle versies'}} · {{j.limit?'maximaal '+j.limit+' documenten':j.scopeformat?'binnen de selectie':'alle documenten'}}</p>
  <LibraryProgress :job="displayProgress(j)" :checked="checked" />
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
  <Button v-if="['inventory-requested','inventorying'].includes(j.phase)" type="button" severity="danger" outlined
    label="Inventarisatie afbreken" :disabled="busy" @click="run(()=>cancelInventory(j.job))"/>
  <p v-if="j.versioncount!=null && j.phase!=='preview'">{{j.selected}} van {{j.available}} documenten · {{j.foldercount}} mappen · {{j.versioncount}} versies · geselecteerd {{volume(j.selectedbytes)}}</p>

  <p v-if="j.created!==undefined && j.created!==null">Aangemaakt {{j.created}} · Bijgewerkt {{j.updated}} · Overgeslagen {{j.skipped}} · Conflicten {{j.conflicted}} · Mislukt {{j.failed}} · Geschreven {{volume(j.writtenbytes)}}</p>
  <p v-if="!j.limits && downloadDetail(j)">{{downloadDetail(j)}}</p>
  <template v-if="j.limits">
   <TransferOverview :job="j" :limits="j.limits"/>
   <TransferLimits :allowSampling="j.sync==='current' && j.sampledstopped!=='yes'" :value="j.limits"  :save="values=>changeLimits(j.job,values)"/>
  </template>
  <p v-if="j.sampledstopped==='yes' && j.limits && !j.limits.trustImport" role="alert">Steekproef gestopt na een afwijking. Nieuwe pakketten krijgen volledige controle.</p>
  <p v-if="j.limits?.trustImport">Nieuwe pakketten vertrouwen op de import en metadata.</p>
  <p v-if="j.limits?.trustImport || j.limits?.sampling || Number(j.metadataonly) || Number(j.sampled)">Gekopieerd · SHA-256 gecontroleerd {{Number(j.created||0)+Number(j.updated||0)-Number(j.metadataonly||0)}} (waarvan {{j.sampled||0}} steekproeven) · alleen metadata gecontroleerd {{j.metadataonly||0}} ({{volume(j.metadatabytes)}})</p>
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
  <template v-if="j.phase==='preview'">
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
  <p v-if="['completed','failed','indeterminate'].includes(j.phase)">Tijdelijke opslag: {{j.cleaned==='yes'?'opgeruimd':'opruiming wordt verwerkt; bij fouten geldt zeven dagen bewaartijd'}}.</p>
 </template>
 <template v-else><p v-if="j.revisions">{{j.revisions}} versies gecontroleerd · {{j.differences}} afwijkingen</p><p v-if="j.mapped">Gemapte auteur: {{j.mapped}}</p><p v-if="j.fallback">Indiener als auteur: {{j.fallback}}</p></template>
 <p v-if="j.error">{{j.error}}</p>
</article></section>
</template></template></main></template>
<style>
fieldset{border:1px solid #d3dee0;border-radius:.5rem}.mode{display:flex;align-items:center;gap:.5rem;margin:.5rem 0}.mode input{accent-color:#047857}
*{box-sizing:border-box}body{margin:0;background:#f4f6f7;color:#18323c;font:16px/1.5 'Segoe UI',sans-serif}header,main{padding:1.2rem max(5vw,1.2rem)}header{display:flex;justify-content:space-between;align-items:center;background:#173944;color:white}header a{color:white}main{max-width:980px;margin:2rem auto}h1{font-size:clamp(2rem,4vw,3rem);margin:.5rem 0 1.5rem}form,article{padding:1.25rem;background:white;border:1px solid #d3dee0;border-radius:.5rem;margin:1rem 0}label{display:grid;gap:.3rem;margin-bottom:.8rem}section{margin-top:2rem}small{display:block;color:#546a75;overflow-wrap:anywhere}[role=alert]{color:#8e322d}
</style>

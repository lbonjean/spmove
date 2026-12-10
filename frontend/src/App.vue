<script setup lang="ts">
import {ref,onMounted,onUnmounted} from 'vue'
import Button from 'primevue/button'
import InputText from 'primevue/inputtext'
import Select from 'primevue/select'

type Library={id:string,name:string}
type Grant={side:string,site:string,principal:string,role:string,ready:boolean}
type Job={job:string,file:string,phase:string,revisions?:string,differences?:string,mapped?:string,fallback?:string,error?:string}
const user=ref(''), ready=ref(false), busy=ref(false), error=ref(''), notice=ref('')
const statusError=ref('')
const signInSide=ref('')
const grants=ref<Grant[]>([])
const source=ref(''),destination=ref(''),file=ref('')
const sources=ref<Library[]>([]),destinations=ref<Library[]>([])
const sourceDrive=ref(''),destDrive=ref(''),jobs=ref<Job[]>([])
const labels:Record<string,string>={requested:'Aangevraagd',preparing:'In voorbereiding',dispatching:'Import wordt gecontroleerd',submitted:'In verwerking',verified:'Gecontroleerd',mismatch:'Afwijkingen gevonden',failed:'Mislukt',indeterminate:'Handmatige controle nodig'}
async function api(action:string, data?:object) {
 const r=await fetch('/api/operator/'+action,data?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}:{})
 const result=await r.json().catch(()=>({}))
 if(!r.ok){signInSide.value=result.signInSide || '';throw Error(result.message || 'De aanvraag is mislukt.')}
 return result
}
async function refresh(first=false){
 const r=await api('jobs'); jobs.value=r.jobs;statusError.value=''
 if(first){const saved=new URLSearchParams(location.search);source.value=saved.get('source') || r.source; destination.value=saved.get('destination') || r.destination}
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
async function submit(){
 const r=await api('submit',{source:source.value,destination:destination.value,sourcedrive:sourceDrive.value,destdrive:destDrive.value,file:file.value})
 notice.value='Opdracht '+r.job+' is ingediend.';file.value='';await refresh().catch(e=>{statusError.value=e.message})
}
let timer:ReturnType<typeof setInterval>
onMounted(async()=>{await run(async()=>{
 const r=await fetch('/.auth/me');user.value=(await r.json()).clientPrincipal?.userDetails || ''
 if(user.value){await refresh(true);timer=setInterval(()=>refresh().catch(e=>{statusError.value=e.message}),15000)}
});ready.value=true})
onUnmounted(()=>clearInterval(timer))
</script>
<template>
<header><strong>SharePoint-kopie</strong><span v-if="user">{{user}} · <a href="/.auth/logout">Afmelden</a></span></header>
<main><h1>Document kopiëren</h1>
<p v-if="error" role="alert">{{error}}</p><p v-if="notice" role="status">{{notice}}</p>
<Button v-if="signInSide" :label="signInSide==='source'?'Aanmelden bij brontenant':'Aanmelden bij doeltenant'" @click="run(signIn)" :disabled="busy"/>
<a v-if="ready && !user" href="/.auth/login/aad?post_login_redirect_uri=/">Aanmelden met Microsoft</a>
<template v-if="user && source">
<form @submit.prevent="run(choose)"><label>Bronlink<InputText required type="url" v-model="source" @update:model-value="reset"/></label><label>Doellink<InputText required type="url" v-model="destination" @update:model-value="reset"/></label><Button type="submit" label="Bibliotheken ophalen" :disabled="busy"/></form>
<section v-if="grants.some(g=>!g.ready)"><h2>Sitetoegang instellen</h2><p v-for="g in grants" :key="g.side">{{g.site}} · {{g.principal}} · {{g.role}} · {{g.ready?'Aanwezig':'Ontbreekt'}}</p><Button label="Ontbrekende sitegrants toestaan" @click="run(setupAccess)" :disabled="busy"/></section>
<form v-if="sources.length && destinations.length" @submit.prevent="run(submit)"><label>Bronbibliotheek<Select v-model="sourceDrive" :options="sources" optionLabel="name" optionValue="id"/></label><label>Doelbibliotheek<Select v-model="destDrive" :options="destinations" optionLabel="name" optionValue="id"/></label><label>Bestandsnaam of pad binnen de bronbibliotheek<InputText required v-model="file"/></label><Button type="submit" label="Kopie starten" :disabled="busy || grants.some(g=>!g.ready) || !sourceDrive || !destDrive || !file.trim()"/></form>
<section><h2>Mijn opdrachten</h2><p v-if="statusError" role="alert">Status ophalen mislukt. {{statusError}} De ingediende opdracht loopt verder.</p><p v-if="!jobs.length && !statusError">Je hebt nog geen kopieopdrachten ingediend.</p>
<article v-for="j in jobs" :key="j.job"><strong>{{j.file}}</strong> · {{labels[j.phase] || j.phase}}<small>{{j.job}}</small><p v-if="j.revisions">{{j.revisions}} versies gecontroleerd · {{j.differences}} afwijkingen</p><p v-if="j.mapped">Gemapte auteur: {{j.mapped}}</p><p v-if="j.fallback">Indiener als auteur: {{j.fallback}}</p><p v-if="j.error">{{j.error}}</p></article></section>
</template></main></template>
<style>
*{box-sizing:border-box}body{margin:0;background:#f4f6f7;color:#18323c;font:16px/1.5 'Segoe UI',sans-serif}header,main{padding:1.2rem max(5vw,1.2rem)}header{display:flex;justify-content:space-between;align-items:center;background:#173944;color:white}header a{color:white}main{max-width:980px;margin:2rem auto}h1{font-size:clamp(2rem,4vw,3rem);margin:.5rem 0 1.5rem}form,article{padding:1.25rem;background:white;border:1px solid #d3dee0;border-radius:.5rem;margin:1rem 0}label{display:grid;gap:.3rem;margin-bottom:.8rem}section{margin-top:2rem}small{display:block;color:#546a75;overflow-wrap:anywhere}[role=alert]{color:#8e322d}
</style>

<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, ref, watch} from 'vue'
import Button from 'primevue/button'
import InputText from 'primevue/inputtext'
import Select from 'primevue/select'
import {apiError, type SelectionApi} from './selection-tree'
import {createdFolder, createdLibrary, descend, readFolders, targetFields, DestinationReplyError,
  type DestinationFolder, type DestinationLibrary, type FolderPage} from './destination'

const props=defineProps<{folders:boolean,api:SelectionApi,source:string,destination:string,disabled:boolean}>()
const drive=defineModel<string>('drive',{required:true})
const libraries=defineModel<DestinationLibrary[]>('libraries',{required:true})
const trail=defineModel<DestinationFolder[]>('trail',{required:true})
const emit=defineEmits<{chosen:[],denied:[message:string, signInSide?:string, operation?:string], pending:[busy:boolean], writing:[busy:boolean]}>()
const editing=ref<''|'library'|'folder'>('')
const browsing=ref(false)
const draft=ref<DestinationFolder[]>([])
const page=ref<FolderPage>()
const entry=ref<HTMLDivElement>()
const name=ref(''), error=ref(''), notice=ref('')
const loading=ref(false), uncertain=ref(false)
const active=computed(()=>browsing.value || !!editing.value)
const blocked=computed(()=>props.disabled || loading.value)
const parent=computed(()=>browsing.value ? draft.value : trail.value)
const chosen=computed(()=>trail.value.at(-1)?.path || 'Hoofdmap')
const label=computed(()=>editing.value==='library'?'bibliotheek':'map')
const valid=computed(()=>name.value!=='' && name.value.trim()===name.value && !/[\\/"*:<>?|]/.test(name.value) && !name.value.endsWith('.'))
let pending:AbortController|undefined

watch(active,open=>emit('pending',open),{flush:'sync'})
watch(()=>loading.value && !!editing.value,value=>emit('writing',value),{flush:'sync'})
function close() {
  pending?.abort()
  pending=undefined
  loading.value=browsing.value=uncertain.value=false
  editing.value=name.value=error.value=''
  draft.value=[]
  page.value=undefined
}
watch([()=>props.source,()=>props.destination,drive],()=>{
  close()
  notice.value=''
},{flush:'sync'})
onBeforeUnmount(close)

function edit(kind:'library'|'folder') {
  if(blocked.value)return
  editing.value=kind
  name.value=notice.value=error.value=''
  uncertain.value=false
  nextTick(()=>entry.value?.querySelector('input')?.focus())
}
function cancel() {
  if(loading.value && editing.value)return
  if(browsing.value && editing.value){
    editing.value=name.value=error.value=''
    if(uncertain.value)browse(draft.value)
    uncertain.value=false
  }else close()
}
function choose(next:DestinationFolder[]) {
  trail.value=next
  if(props.folders)emit("chosen")
  close()
}

async function request(action:'library'|'folder'|'folders', fields:object, apply:(value:unknown)=>void) {
  const controller=new AbortController()
  pending=controller
  loading.value=true
  error.value=notice.value=''
  try{
    const value=await props.api('destination/'+action,{source:props.source,destination:props.destination,...fields},controller.signal)
    if(controller===pending)apply(value)
  }catch(cause){
    if(controller!==pending)return
    const data=apiError(cause)
    // A held library blocks the request before SharePoint can receive a write.
    const reserved=action==='folder' && data?.status===409 && data.operation==='destination-reserved'
    if(action!=='folders' && !reserved && (!data || data.status>=500 || data.status===409))uncertain.value=true
    error.value=cause instanceof DestinationReplyError ? cause.message : data?.message || (action==='folders'?'De map kon niet worden geopend. Vernieuw de lijst.':
      'Aanmaak niet bevestigd. Controleer eerst of de '+label.value+' al bestaat.')
    if(data && [401,403].includes(data.status) && (data.signInSide || data.operation))
      emit('denied',error.value,data.signInSide,data.operation)
  }finally{
    if(pending===controller){
      pending=undefined
      loading.value=false
    }
  }
}

function browse(next:DestinationFolder[], more=false) {
  if(!drive.value || blocked.value)return
  const previous=more?page.value:undefined
  browsing.value=true
  draft.value=next
  page.value=previous
  request('folders',{destdrive:drive.value,...targetFields(next.at(-1)),page:previous?.page},value=>{
    page.value=readFolders(value,next,previous)
  })
}
function create() {
  if(blocked.value || !editing.value || !valid.value || uncertain.value)return
  const leaf=name.value
  if(editing.value==='library'){
    request('library',{name:leaf},value=>{
      const library=createdLibrary(value,leaf,libraries.value)
      libraries.value=[...libraries.value,library]
      drive.value=library.id
      choose([])
      nextTick(()=>{if(drive.value===library.id)notice.value='Bibliotheek '+leaf+' aangemaakt en geselecteerd.'})
    })
  }else{
    const base=parent.value
    request('folder',{name:leaf,destdrive:drive.value,...targetFields(base.at(-1))},value=>{
      choose(createdFolder(value,leaf,base))
      notice.value='Map '+leaf+' aangemaakt en geselecteerd.'
    })
  }
}
</script>

<template>
  <div class="destination" @keydown.esc.prevent="cancel">
    <div class="row">
      <label>Doelbibliotheek
        <Select v-model="drive" :options="libraries" optionLabel="name" optionValue="id" aria-label="Doelbibliotheek"
          :placeholder="libraries.length?'Kies een bibliotheek':'Nog geen bibliotheken'" :disabled="active || blocked || !libraries.length"/>
      </label>
      <Button v-if="!active" label="Nieuwe bibliotheek" type="button" outlined size="small" :disabled="blocked" @click="edit('library')"/>
    </div>
    <div v-if="folders && drive && !active" class="location row">
      <div class="path">Doelmap <strong>{{chosen}}</strong></div>
      <Button label="Map kiezen" type="button" outlined size="small" :disabled="blocked" @click="browse(trail)"/>
      <Button label="Nieuwe map" type="button" outlined size="small" :disabled="blocked" @click="edit('folder')"/>
    </div>
    <div class="panel" v-if="active">
      <div v-if="editing" ref="entry">
        <small v-if="editing==='folder'">In {{parent.at(-1)?.path || 'de hoofdmap'}}</small>
        <label>Naam nieuwe {{label}}
          <InputText v-model="name" :maxlength="255" autocomplete="off" :disabled="blocked || uncertain" @keydown.enter.prevent="create"/>
        </label>
        <small v-if="name && !valid">Vul één naam in zonder pad, punt op het einde of spaties aan de rand.</small>
        <div class="row">
          <Button type="button" :label="editing==='library'?'Bibliotheek aanmaken':'Map aanmaken'" size="small"
            :disabled="blocked || !valid || uncertain" @click="create"/>
          <Button type="button" label="Annuleren" text size="small" :disabled="loading" @click="cancel"/>
        </div>
      </div>
      <template v-else>
        <div class="row">
          <nav aria-label="Pad van de doelmap">
            <button type="button" :disabled="blocked || !draft.length" @click="browse([])">Hoofdmap</button>
            <template v-for="(folder,index) in draft" :key="folder.id">
              <span aria-hidden="true"> / </span>
              <button type="button" :disabled="blocked || index===draft.length-1" @click="browse(draft.slice(0,index+1))">{{folder.path.split('/').at(-1)}}</button>
            </template>
          </nav>
          <Button type="button" text size="small" label="Mappen vernieuwen" @click="browse(draft)" :disabled="blocked"/>
        </div>
        <div v-if="page" class="folders">
          <button v-for="item in page.items" :key="item.id" type="button" :disabled="blocked" :aria-label="'Open '+item.name"
            @click="browse(descend(draft,item))">
            <svg width="20" height="20" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"><path d="M3 19V5h7l2 3h9v11z"/></svg>
            <span>{{item.name}}</span><span aria-hidden="true">›</span>
          </button>
          <small v-if="!page.items.length">{{page.page?'Nog geen mappen op deze pagina.':'Geen submappen.'}}</small>
          <Button v-if="page.page" type="button" size="small" text label="Meer mappen laden" :disabled="blocked || !!error" @click="browse(draft,true)"/>
        </div>
        <div class="row">
          <Button type="button" size="small" label="Deze map kiezen" :disabled="blocked || !page || !!error" @click="choose(draft)"/>
          <Button type="button" size="small" outlined label="Nieuwe map" :disabled="blocked || !page || !!error" @click="edit('folder')"/>
          <Button type="button" size="small" text label="Annuleren" @click="cancel"/>
        </div>
      </template>
      <small v-if="loading" role="status">{{editing?'Bezig met aanmaken…':'Mappen ophalen…'}}</small>
      <div v-if="error" role="alert">{{error}}
        <small v-if="uncertain">Annuleer en controleer de lijst via {{editing==='library'?'Bibliotheken ophalen':'Map kiezen'}}.</small>
      </div>
    </div>
    <small v-if="notice" role="status">{{notice}}</small>
  </div>
</template>

<style scoped>
.destination{margin:.5rem 0 1.15rem;overflow-wrap:anywhere}
.row{display:flex;flex-wrap:wrap;gap:.45rem;align-items:center}
.row label,.path,nav{flex:1 1 13rem;min-width:0;margin:0}
.row label+button{align-self:end}
:is(input,.p-select){min-width:0;width:100%}
.path strong{display:block}
.location,.panel{margin-top:.7rem;background:#f2f7f7;padding:.7rem .85rem;border-radius:.45rem}
small,[role=alert]{margin:.45rem 0}
nav button,.folders>button:not(.p-button){cursor:pointer;border:none;background:transparent;color:#046447;font:inherit;text-align:left;overflow-wrap:anywhere}
nav button{padding:.25rem 0;text-decoration:underline}
nav button:disabled{color:#18323c;cursor:default;text-decoration:none}
.folders{margin:.6rem 0;background:white;max-height:17rem;overflow:auto;border-radius:.35rem}
.folders small{padding:.45rem .75rem}
.folders>button:not(.p-button){width:100%;display:grid;grid-template-columns:20px minmax(0,1fr) 12px;gap:.65rem;align-items:center;padding:.5rem .75rem;border-bottom:1px solid #e6eeee}
.folders>button:not(.p-button):hover{background:#e3f2ed}
.folders>button:focus-visible{outline-offset:-3px}
</style>

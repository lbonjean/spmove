<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref} from 'vue'
import InputText from 'primevue/inputtext'
import Button from 'primevue/button'
import Select from 'primevue/select'
import {targetFields, type DestinationFolder} from './destination'
import {apiError, dirty, profileList, readProfile, type Summary, type Selection, type SelectionApi} from './selection-tree'

const props = defineProps<{api:SelectionApi,source:string,destination:string,sourcedrive:string,destdrive:string,target?:DestinationFolder,disabled:boolean}>()
const selection = defineModel<Selection>({required:true})
const emit = defineEmits<{denied:[message:string, signInSide?:string, operation?:string], pending:[busy:boolean]}>()
const profiles = ref<Summary[]>([])
const picked = ref(selection.value.profile?.id || '')
const name = ref(selection.value.profile?.name || '')
const active = computed(()=>selection.value.profile)
const changed = computed(()=>dirty(selection.value))
const error = ref('')
const notice = ref('')
const loading = ref(false)
const blocked = computed(()=>props.disabled || loading.value)
const canSave = computed(()=>!blocked.value && !!name.value.trim() && selection.value.rules.some(rule=>rule.include)
  && (!active.value || changed.value || name.value.trim()!==active.value.name))
let pending:AbortController|undefined

async function request(action:'profiles'|'profile'|'save-profile', fields:{id?:string,name?:string,edit?:string,scope?:object}={}) {
  if (pending) return
  const {source,destination,sourcedrive,destdrive} = props
  const controller = new AbortController()
  pending = controller
  loading.value = true
  error.value = notice.value = ''
  if (action!=='profiles') emit('pending',true)
  try {
    const data = await props.api(action,{source,destination,sourcedrive,destdrive,...targetFields(props.target),...fields},controller.signal)
    if (pending!==controller) return
    if (action==='profiles') {
      profiles.value = profileList(data)
      return
    }
    const saved = readProfile(data,sourcedrive,fields.id)
    if(saved.rules.some(r=>!r.include || r.kind!=='folder' || !r.path.length)){
      picked.value = name.value = ''
      selection.value={rules:[]}
      error.value='Dit profiel bevat bestanden, uitzonderingen of de hoofdmap. Kies de bronmappen opnieuw.'
      return
    }
    const {id,revision} = saved
    profiles.value = [...profiles.value.filter(row=>row.id!==id),{id,revision,name:saved.name}]
    selection.value = {profile:saved,rules:[...saved.rules]}
    picked.value = id
    name.value = saved.name
    notice.value = action==='profile'?'Profiel geopend.':'Profiel opgeslagen.'
  } catch (cause) {
    if (pending!==controller) return
    const data = apiError(cause)
    error.value = data?.message || 'Profielen laden of opslaan is mislukt. Probeer het opnieuw.'
    if (data && [401,403].includes(data.status) && (data.signInSide || data.operation))
      emit('denied',error.value,data.signInSide,data.operation)
  } finally {
    if (pending===controller) {
      pending = undefined
      loading.value = false
      if (action!=='profiles') emit('pending',false)
    }
  }
}

function openProfile() {
  if (!picked.value || blocked.value) return
  if ((changed.value || !active.value && selection.value.rules.length) &&
      !window.confirm('Je huidige keuzes vervangen door dit opgeslagen profiel?')) return
  request('profile',{id:picked.value})
}
function save() {
  if (!canSave.value) return
  const reference = active.value?{id:active.value.id,edit:active.value.edit}:{}
  request('save-profile',{...reference,name:name.value.trim(),scope:{format:1,rules:selection.value.rules}})
}
function detach() {
  selection.value = {rules:selection.value.rules}
  picked.value = name.value = notice.value = error.value = ''
}
onMounted(()=>request('profiles'))
onBeforeUnmount(()=>{
  pending?.abort()
  pending = undefined
  emit('pending',false)
})
</script>
<template>
  <div class="profiles">
    <strong>Mijn selectieprofielen</strong>
    <small>Een profiel hoort bij je account, deze bronbibliotheek en deze doellocatie. Opslaan verandert niets in SharePoint.</small>
    <div v-if="profiles.length" class="controls">
      <label>Opgeslagen profiel
        <Select v-model="picked" aria-label="Opgeslagen profiel" :options="profiles" optionLabel="name" optionValue="id"
                placeholder="Kies een profiel" :disabled="blocked"/>
      </label>
      <Button type="button" label="Profiel openen" size="small" outlined @click="openProfile" :disabled="blocked || !picked"/>
    </div>
    <div class="controls">
      <label>Profielnaam
        <InputText v-model="name" :maxlength="120" :disabled="blocked" @keydown.enter.prevent="save"/>
      </label>
      <Button type="button" :label="active?'Profiel bijwerken':'Selectie opslaan'" size="small" outlined @click="save" :disabled="!canSave"/>
      <Button v-if="active" type="button" label="Profiel losmaken" size="small" text @click="detach" :disabled="blocked"/>
    </div>
    <small v-if="loading" role="status">Profielen verwerken…</small>
    <div v-if="error" role="alert">
      {{error}}
      <Button type="button" label="Lijst vernieuwen" text size="small" @click="request('profiles')" :disabled="blocked"/>
    </div>
    <small v-if="active" aria-live="polite">{{notice}} Actief profiel · {{active.name}} · revisie {{active.revision}}.
    </small>
    <small v-if="changed" role="status">Je keuzes zijn gewijzigd. Werk het profiel bij voor een nieuwe revisie of maak het los voor een eenmalige kopie.</small>
  </div>
</template>
<style scoped>
.profiles {min-width:0;margin-block:1rem;padding:.75rem;border-radius:.4rem;background:#f4f6f7}
.controls {display:flex;flex-wrap:wrap;gap:.45rem;align-items:end;margin-block:.6rem}
.controls label {flex:1 1 13rem;min-width:0;margin:0}
.controls :is(input,.p-select) {width:100%;min-width:0}
</style>

<script setup lang="ts">
import {ref,watch} from 'vue'
import Button from 'primevue/button'
import {transferLimits,type Limits} from './library-form'

const props=defineProps<{value:Limits,service?:boolean,allowSampling?:boolean,save?:(value:Limits)=>Promise<void>}>()
const emit=defineEmits<{change:[value:Limits]}>()
const draft=ref({...props.value})
const dirty=ref(false),saving=ref(false),message=ref(''),problem=ref('')
watch(()=>props.value, v=>{if(!dirty.value)draft.value={...v}})
function edit(){
 dirty.value=true
 message.value=problem.value=''
 if(!props.save)emit('change',{...draft.value})
}
function reset(){
 draft.value={...props.value}
 dirty.value=false
 message.value=problem.value=''
}
async function apply(){
 if(!props.save||saving.value)return
 saving.value=true
 message.value=problem.value=''
 try{
  const limits=transferLimits(draft.value)
  await props.save({...limits,revision:draft.value.revision})
  dirty.value=false
  message.value='Opgeslagen. De nieuwe instellingen gelden bij de volgende verdeling.'
 }catch(e){problem.value=(e as Error).message}
 finally{saving.value=false}
}
</script>
<template>
 <details class="limits">
  <summary>Opdrachtinstellingen · maximaal {{value.download}} downloads en {{value.upload}} uploads</summary>
  <p>Maximaal aantal pakketten tegelijk. De Worker kan tijdelijk minder werk toelaten bij vertraging of throttling.</p>
  <fieldset :disabled="saving">
   <label>Download van de bron (1–8)
    <input required type="number" min="1" max="8" step="1" v-model.number="draft.download" @input="edit"/>
   </label>
   <label>Upload en import in SharePoint (1–10)
    <input required type="number" min="1" max="10" step="1" v-model.number="draft.upload" @input="edit"/>
   </label>
   <label v-if="!service" class="sampling">
    <input type="checkbox" v-model="draft.trustImport" @change="draft.sampling=false;edit()"/>
    Vertrouw op import en metadata
    <small>Geen inhoudshashes, steekproeven of downloads uit de doelbibliotheek. Bij gelijke metadata kunnen inhoudsverschillen onopgemerkt blijven.</small>
   </label>
   <label v-if="!service && allowSampling && !draft.trustImport" class="sampling">
    <input type="checkbox" v-model="draft.sampling" @change="edit"/>
    Steekproef bij nieuwe bestanden
    <small>Per importpakket één willekeurige SHA-256-controle per begonnen groep van 100. Overige bestanden worden op identiteit, grootte, versie, auteur en tijdstip gecontroleerd.</small>
   </label>
  </fieldset>
  <template v-if="save">
   <small>Wijzigingen gelden voor nieuwe pakketten. Lopende pakketten behouden hun controlewijze.</small>
   <div class="buttons">
    <Button type="button" label="Instellingen opslaan" :disabled="saving||!dirty" @click="apply"/>
    <Button type="button" label="Wijzigingen annuleren" outlined :disabled="saving||!dirty" @click="reset"/>
   </div>
   <p role="status" v-if="message">{{message}}</p>
   <p role="alert" v-if="problem">{{problem}}</p>
  </template>
 </details>
</template>
<style scoped>
.limits{margin:1rem 0}summary{cursor:pointer;color:#006852;font-weight:600}
fieldset{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,15rem),1fr));gap:1rem;padding:1rem;margin:0 0 .6rem}
label{margin:0}.sampling{grid-column:1/-1;display:block}.sampling input{width:auto;accent-color:#047857}input{font:inherit;padding:.45rem;border:1px solid #98acb3;border-radius:.35rem;width:100%}
.buttons{display:flex;flex-wrap:wrap;gap:.6rem;margin-top:.7rem}
</style>

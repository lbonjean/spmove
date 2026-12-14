<script setup lang="ts">
import {filterNames, phaseLabels, type Filter, type Choice} from './job-overview'
import Button from 'primevue/button'

const props=defineProps<{
  administrative:boolean, archived:boolean, busy:boolean, loading:boolean, total:number,
  page:number, next:boolean, checked:number, message:string,
  filters:Partial<Record<Filter,string>>, options:Partial<Record<Filter,Choice[]>>
}>()
const emit=defineEmits<{
  filter:[key:Filter, value:string], archived:[enabled:boolean], page:[forward:boolean], refresh:[]
}>()
const names:Record<Filter,string>={submitter:'Ingediend door', status:'Status', source:'Bronbibliotheek', destination:'Doelbibliotheek'}
const empty:Record<Filter,string>={submitter:'Alle indieners', status:'Alle statussen', source:'Alle bronnen', destination:'Alle doelen'}
function choices(field:Filter){
  const values=props.options[field] || [], selected=props.filters[field]
  const label=field==='submitter'?'Gekozen indiener (geen resultaten)':selected
  return selected && label && !values.some(item=>item.value===selected)?[{value:selected,label}, ...values]:values
}
</script>

<template>
  <div class="job-toolbar" aria-label="Opdrachtfilters" role="group">
    <div v-if="administrative" class="filters">
      <label v-for="field in filterNames" :key="field">
        {{names[field]}}
        <select :aria-label="names[field]" :value="filters[field] || ''" :disabled="busy" @change="emit('filter',field,($event.target as HTMLSelectElement).value)">
          <option value="">{{empty[field]}}</option>
          <option v-for="choice in choices(field)" :key="choice.value" :value="choice.value">
            {{field==='status'?phaseLabels[choice.value] || choice.label:choice.label}}
          </option>
        </select>
      </label>
    </div>
    <div class="tools">
      <label class="show-archive">
        <input type="checkbox" :checked="archived" :disabled="busy" @change="emit('archived', ($event.target as HTMLInputElement).checked)"/>
        Gearchiveerde opdrachten tonen
      </label>
      <Button type="button" label="Vernieuwen" text size="small" :disabled="loading || busy" @click="emit('refresh')"/>
    </div>
    <div class="tools status">
      <small v-if="checked">
        {{total}} {{total===1?'opdracht':'opdrachten'}} · Gecontroleerd om {{new Date(checked).toLocaleTimeString('nl-BE')}} · elke 15 seconden
      </small>
      <small v-else-if="loading" role="status">Opdrachten ophalen…</small>
      <div v-if="page>1 || next" class="pages" aria-label="Paginakeuze">
        <Button label="Vorige" type="button" size="small" outlined :disabled="page===1 || loading || busy" @click="emit('page',false)"/>
        <span>Pagina {{page}}</span>
        <Button label="Volgende" type="button" size="small" outlined :disabled="!next || loading || busy" @click="emit('page',true)"/>
      </div>
    </div>
    <p v-if="message" role="alert">{{message}}</p>
    <p v-if="checked && !total && !message">Geen opdrachten voor deze weergave.</p>
  </div>
</template>

<style scoped>
.job-toolbar{margin-block:1rem}
.filters{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,11rem),1fr));gap:.8rem}
.filters label{min-width:0;font-size:.88rem;font-weight:600;grid-template-columns:minmax(0,1fr)}
select{width:100%;padding:.55rem;border:1px solid #b8cbcf;border-radius:.4rem;font:inherit;font-weight:400;background:white;color:#193946}
.tools,.pages,.show-archive{display:flex;align-items:center;gap:.55rem;flex-wrap:wrap}
.tools{justify-content:space-between}
.show-archive{margin:0;cursor:pointer;font-size:.95rem;display:grid;grid-template-columns:auto 1fr}
input{width:1.04rem;height:1.04rem;margin:0;accent-color:#047857}
.status{margin-top:.55rem;border-top:1px solid #d3dee0;padding-top:.7rem}
.pages{font-size:.875rem}
</style>

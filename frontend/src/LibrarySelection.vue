<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, reactive, ref} from 'vue'
import Tree from 'primevue/tree'
import type {TreeNode} from 'primevue/treenode'
import {FolderBrowser, PageError, key, choose, selectionIndex, type Entry, type Folder, type Selection} from './selection-tree'

const props = defineProps<{source:string,destination:string,sourcedrive:string,name:string,disabled:boolean}>()
const selection = defineModel<Selection>({required:true})
const emit = defineEmits<{denied:[message:string, signInSide?:string, operation?:string]}>()
const now = ref(Date.now())
let timer:ReturnType<typeof setInterval> | undefined
const browser = reactive(new FolderBrowser(props.sourcedrive, async(parent,page,signal)=>{
  const {source,destination,sourcedrive} = props
  const response = await fetch('/api/operator/children',{method:'POST',headers:{'Content-Type':'application/json'},
    signal,body:JSON.stringify({source,destination,sourcedrive,parent,page})})
  const data = await response.json().catch(()=>({}))
  if (!response.ok) {
    const message = data.message || 'De map laden is mislukt.'
    if (!signal.aborted && [401,403].includes(response.status)) emit('denied',message,data.signInSide,data.operation)
    throw new PageError(message,data.retryAfter,data.expired)
  }
  return data
}))
const root = computed(()=>browser.folders.get('root'))
const rules = computed(()=>selectionIndex(selection.value.rules))
const limit = ref(false)
function change(entry:Entry,include:boolean) {
  if (props.disabled) return false
  const next = choose(selection.value.rules,entry,include)
  limit.value = next.length>256
  if (!limit.value) selection.value = {...selection.value,rules:next}
  return !limit.value
}
function toggle(event:Event,item:TreeNode) {
  if (!change(item.data,item.checked!=='checked')) {
    const box = event.target as HTMLInputElement
    box.checked = item.checked==='checked'
    box.indeterminate = item.checked==='mixed'
  }
}
function name(entry:Entry) {
  return entry.path.join('/') || props.name
}
function keys(event:KeyboardEvent, item:TreeNode) {
  if (props.disabled || item.type==='page' || event.currentTarget!==event.target
    || !['Space','Enter','NumpadEnter'].includes(event.code)) return
  event.preventDefault()
  change(item.data,item.checked!=='checked')
}
const expanded = computed(()=>Object.fromEntries([...browser.folders.keys()].map(id=>[id,true])))
function wait(folder:Folder) {
  return Math.max(0,Math.ceil(((folder.retryAt || 0)-now.value)/1000))
}
function node(entry:Entry):TreeNode {
  const folder = browser.folders.get(key(entry))
  const label = entry.path.at(-1) || props.name
  const children = folder?.rows.map(node)
  if (children && folder && (folder.request || folder.error || !children.length || folder.page || folder.cropped)) {
    children.push({key:'more-'+key(entry),type:'page',label:'Inhoud van '+label,leaf:true,data:folder})
  }
  return {key:key(entry),label,data:entry,leaf:entry.kind==='file',children,checked:rules.value.state(entry)}
}
const tree = computed(()=>[node(browser.root)])
onMounted(()=>{
  browser.load(browser.root)
  timer = setInterval(()=>{now.value=Date.now()},1000)
})
onBeforeUnmount(()=>{clearInterval(timer);browser.clear()})
</script>
<template>
  <div class="picker">
    <small>Een vinkje bij een map geldt ook voor alle onderliggende bestanden en mappen die nog niet zijn geladen.
      Een streepje geeft een uitzondering aan. Vink de map opnieuw aan om alles erin op te nemen.</small>
    <p v-if="!browser.root.id && root?.request" role="status">Bronbibliotheek laden…</p>
    <div v-else-if="!browser.root.id && root?.error">
      <span role="alert">{{root.error}}</span>
      <button type="button" :disabled="!!wait(root)" @click="browser.load(browser.root)">
        Opnieuw proberen {{wait(root) ? '('+wait(root)+' s)' : ''}}
      </button>
    </div>
    <Tree v-else-if="browser.root.id" aria-label="Bestanden en mappen in de bronbibliotheek" scroll-height="26rem"
          :value="tree" :expanded-keys="expanded" @node-expand="browser.load($event.data)"
          @node-collapse="browser.close($event.data)"
          :pt="{nodeToggleButton:({context})=>({'aria-label':(context.expanded?'Sluiten · ':'Openen · ')+context.node.label}),
            node:({context})=>({'aria-checked':context.node.type==='page'?undefined:
              context.node.checked==='mixed'?'mixed':context.node.checked==='checked',
              onKeydown:(event:KeyboardEvent)=>keys(event,context.node)})}">
      <template #default="{node}">
        <label class="choice" @click.stop>
          <input type="checkbox" :checked="node.checked==='checked'" :indeterminate="node.checked==='mixed'"
            :aria-checked="node.checked==='mixed'?'mixed':node.checked==='checked'"
            :aria-label="(node.leaf?'Bestand ':'Map ')+name(node.data)"
            :disabled="disabled" @change="toggle($event,node)"/>
          <span>{{node.label}}</span>
        </label>
        <button type="button" v-if="node.checked==='mixed'" @click.stop="change(node.data,false)"
          :aria-label="'Alles uitsluiten in '+name(node.data)">Alles uitsluiten</button>
      </template>
      <template #page="{node}">
        <span v-if="node.data.request" role="status">Map laden…</span>
        <span v-else-if="node.data.error">
          <span role="alert">{{node.data.error}}</span>
          <button type="button" :disabled="!!wait(node.data)" @click.stop="browser.load(node.data.entry)">
            {{node.data.expired?'Map opnieuw laden':'Opnieuw proberen'}} {{wait(node.data)?'('+wait(node.data)+' s)':''}}
          </button>
        </span>
        <span v-else>
          <span v-if="!node.data.rows.length && !node.data.page" role="status">Lege map</span>
          <button v-if="node.data.page" type="button" @click.stop="browser.load(node.data.entry)">Meer laden</button>
          <button v-if="node.data.cropped" type="button" @click.stop="browser.load(node.data.entry,true)">
            Eerdere items opnieuw laden
          </button>
        </span>
      </template>
    </Tree>
    <small v-if="!selection.rules.length" role="status">Kies minstens één bestand of map.</small>
    <details v-else>
      <summary>Keuzes controleren ({{selection.rules.length}})</summary>
      <ul><li v-for="rule in selection.rules" :key="rule.id">
        {{rule.include?'Opnemen':'Uitsluiten'}} · <span>{{name(rule)}}</span>
      </li></ul>
    </details>
    <p v-if="limit" role="alert">Je kunt maximaal 256 keuzes vastleggen. Kies een bovenliggende map en maak uitzonderingen.</p>
  </div>
</template>
<style scoped>
.picker {min-width:0;margin-block:.6rem;overflow-wrap:anywhere}
.picker :deep(.p-tree-node-label) {min-width:0;white-space:pre-wrap}
.picker :deep(.p-tree) {padding:.4rem;border:1px solid #d3dee0}
.picker :deep(.p-tree-node-children) {padding-inline-start:1rem}
.choice {display:inline-flex;align-items:center;gap:.45rem;margin:0;cursor:pointer}
.choice input {width:1.1rem;height:1.1rem;accent-color:#047857;flex-shrink:0}
summary {cursor:pointer;color:#056649}
li span {white-space:pre-wrap}
button {cursor:pointer;background:transparent;color:#056649;border:0;text-decoration:underline;font:inherit}
button:disabled {color:#546a75;cursor:default}
button:focus-visible {outline:2px solid #047857;outline-offset:2px}
</style>

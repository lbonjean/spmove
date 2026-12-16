import type {ProgressJob} from './library-form'

export type Viewer = {
  id:string
  instance:string
  tenant:string
  label:string
  administrator:boolean
}

export type JobRow = ProgressJob & {
  job:string
  submitter:string
  submitterLabel:string
  sourcename:string
  destname:string
  destpath?:string
  sourceTenant:string
  destinationTenant:string
  kind?:string
  versionmode?:string
  revisions?:string
  differences?:string
  revision:number
  archived:boolean
  canStop:boolean
  canPause?:boolean
  canResume?:boolean
  fileLog?:boolean
  reported?:string
  canArchive:boolean
  canReadReceipt?:boolean
  canRelease?:boolean
  released?:boolean
  previewClosed?:boolean
  remaining?:string
}

export type View = 'jobs' | 'all-jobs'
export const filterNames = ['submitter', 'status', 'source', 'destination'] as const
export type Filter = typeof filterNames[number]
export type Choice = {label:string, value:string}

type Page<T> = {
  viewer:Viewer
  view:View
  jobs:T[]
  total:number
  filters:Partial<Record<Filter, Choice[]>>
  continuation:string|null
  source?:string
  destination?:string
  selection?:string
}
export type ReadPage<T> = (endpoint:string)=>Promise<Page<T>>
type StorageChoice = Pick<Storage,'getItem'|'setItem'>
export type JobChange = 'stop' | 'archive' | 'pause' | 'resume' | 'release'
type Decision = {job:string, key:string, revision:number, archived?:boolean}

export const phaseLabels: Record<string,string> = {
  cancelled:'Afgebroken', cancelling:'Inventarisatie wordt afgebroken',
  'inventory-requested':'Inventarisatie aangevraagd', inventorying:'Bezig met inventariseren',
  preview:'Preview gereed', completed:'Afgerond', requested:'Aangevraagd', preparing:'In uitvoering',
  dispatching:'Import wordt gecontroleerd', submitted:'In verwerking', verified:'Gecontroleerd',
  mismatch:'Afwijkingen gevonden', failed:'Mislukt', indeterminate:'Handmatige controle nodig',
  pausing:'Wordt gepauzeerd', paused:'Gepauzeerd', stopping:'Wordt gestopt', stopped:'Gestopt', review:'Handmatige controle nodig'
}

export function phaseLabel(job:JobRow){
  if(job.phase==='cancelled')return job.previewClosed?'Preview gesloten':'Inventarisatie afgebroken'
  return phaseLabels[job.phase] || 'Onbekend'
}

export function reviewMessage(job:JobRow){
  if(!['review','indeterminate'].includes(job.phase))return ''
  if(job.released)return 'Reservering vrijgegeven. Deze opdracht kan geen bestanden meer plaatsen. Het resultaat blijft ter controle beschikbaar.'
  if(job.canRelease && job.archived)return 'Deze opdracht reserveert nog de hele doelbibliotheek. Geef de reservering vrij om de bibliotheek opnieuw te gebruiken. De opdracht blijft in het archief.'
  if(job.archived)return 'Deze opdracht blijft ter controle staan. Met Uit archief halen maak je ze weer zichtbaar in het standaardoverzicht.'
  if(!job.canArchive)return 'Het resultaat is onzeker. Archiveren is nog niet beschikbaar. Controleer de openstaande acties voordat je de bestemming opnieuw gebruikt.'
  return 'Met Archiveren verwijder je de opdracht voor iedereen uit het standaardoverzicht. Het resultaat blijft onzeker. Bestanden en eventuele reserveringen blijven behouden.'
}

export function stopLabel(job:JobRow){
  if(job.phase==='preview')return 'Preview sluiten'
  if(['inventory-requested','inventorying'].includes(job.phase))return 'Inventarisatie afbreken'
  return 'Stoppen'
}

export function releasePrompt(job:JobRow){
  return ['Reservering van de hele doelbibliotheek definitief vrijgeven?',job.destname,
    'Opdracht '+job.job,'Deze opdracht kan daarna geen bestanden meer plaatsen. Bestaande bestanden blijven behouden.',
    'De opdracht blijft in het archief. Er start geen kopie.'].join('\n')
}

export function stopPrompt(job:JobRow){
  const question=job.phase==='preview'?'Preview sluiten zonder te kopiëren?':
    stopLabel(job)==='Stoppen'?'Deze kopie stoppen?':'Inventarisatie afbreken?'
  const effect=job.phase==='preview'?'Je kunt deze preview daarna niet meer starten.':
    stopLabel(job)==='Stoppen'?
      'Er start geen nieuw werk. SharePoint kan eerder ingediende imports nog afronden. Gekopieerde bestanden blijven staan. Je kunt deze opdracht daarna niet hervatten.':
      'De lopende aanvraag wordt afgerond. Om te kopiëren moet je opnieuw inventariseren.'
  return [question, job.sourcename+' → '+job.destname+(job.destpath?' / '+job.destpath:''), 'Opdracht '+job.job, 'Ingediend door '+job.submitterLabel, effect].join('\n')
}

function key(v:Viewer){
  return ['spmove', v.instance, v.tenant, v.id, 'archived'].join('.')
}

function sameViewer(left:Viewer, right:Viewer){
  return key(left)===key(right) && left.administrator===right.administrator && left.label===right.label
}

function rank(row:JobRow){
  if(['inventory-requested','inventorying','requested','preparing','submitted','dispatching','cancelling','stopping','pausing','paused'].includes(row.phase))return 0
  return ['preview','review','indeterminate'].includes(row.phase)?1:2
}

export function order(a:JobRow,b:JobRow){
  return rank(a)-rank(b) || (Date.parse(b.lastchange||'')-Date.parse(a.lastchange||'')) || a.job.localeCompare(b.job)
}

export class Jobs<T extends JobRow> {
  viewer:Viewer|null=null
  view:View='jobs'
  rows:T[]=[]
  filters:Partial<Record<Filter, string>>={}
  options:Partial<Record<Filter, Choice[]>>={}
  archived=false
  nextPage:string|null=null
  pages:string[]=['']
  total=0
  checked=0
  message=''
  loading=false
  pending=false
  active=true
  private generation=0
  private session=0
  private retry:{action:JobChange, body:Decision}|null=null
  private storage:StorageChoice|undefined

  constructor(storage?:StorageChoice){
    this.storage=storage
  }

  private clearRows(){
    this.generation++
    this.rows=[]
    this.total=0
    this.checked=0
    this.message=''
    this.nextPage=null
    this.loading=false
  }

  private restart(){
    this.clearRows()
    this.pages=['']
  }

  reset(){
    this.session++
    this.restart()
    this.viewer=null
    this.view='jobs'
    this.archived=false
    this.options={}
    this.filters={}
    this.retry=null
    this.pending=false
  }

  switchView(view:View){
    if(view==='all-jobs' && !this.viewer?.administrator)return false
    this.restart()
    this.view=view
    this.options={}
    return true
  }

  filter(name:Filter, value:string){
    if(this.view!=='all-jobs'||!this.viewer?.administrator)return
    this.restart()
    if(value)this.filters[name]=value
    else delete this.filters[name]
  }

  archiveFilter(enabled:boolean){
    if(!this.viewer)return
    this.restart()
    this.archived=enabled
    try{this.storage?.setItem(key(this.viewer),String(enabled))}catch{/* Storage is optional. */}
  }

  page(forward:boolean){
    if(forward && this.nextPage)this.pages.push(this.nextPage)
    else if(!forward && this.pages.length>1)this.pages.pop()
    else return false
    this.clearRows()
    return true
  }

  private endpoint(){
    const query=new URLSearchParams()
    if(this.archived)query.set('archived','true')
    if(this.view==='all-jobs'){
      for(const field of filterNames){
        const value=this.filters[field]
        if(value)query.set(field,value)
      }
    }
    const token=this.pages[this.pages.length-1]
    if(token)query.set('continuation',token)
    return this.view+(query.size?'?'+query.toString():'')
  }

  async refresh(read:ReadPage<T>, identityChanged:()=>void):Promise<Page<T>|undefined>{
    if(!this.active)return
    const generation=++this.generation
    this.loading=true
    try{
      const data=await read(this.endpoint())
      if(generation!==this.generation)return
      if(!data.viewer?.id || !data.viewer.tenant || !data.viewer.instance || !data.viewer.label ||
          typeof data.viewer.administrator!=='boolean' || data.view!==this.view ||
          (this.view==='all-jobs' && !data.viewer.administrator) || !Array.isArray(data.jobs) ||
          (this.view==='jobs' && data.jobs.some(j=>j.submitter!==data.viewer.id))){
        throw Object.assign(Error(),{status:403})
      }
      const changed=this.viewer && !sameViewer(this.viewer,data.viewer)
      if(changed){
        this.reset()
        identityChanged()
      }
      if(!this.viewer){
        this.viewer=data.viewer
        try{this.archived=this.storage?.getItem(key(data.viewer))==='true'}catch{this.archived=false}
        if(changed || this.archived)return this.refresh(read,identityChanged)
      }
      this.rows=data.jobs.slice().sort(order)
      this.total=data.total
      this.options=this.view==='all-jobs'?data.filters:{}
      this.nextPage=data.continuation
      this.checked=Date.now()
      this.message=''
      return data
    }catch(error){
      if(generation!==this.generation)return
      const status=(error as {status?:number}).status
      if(status===401 || status===403){
        const previous=this.view
        this.reset()
        identityChanged()
        if(previous==='all-jobs')return this.refresh(read,identityChanged)
        this.message='Meld je opnieuw aan met een account met toegang.'
        return
      }
      if(status===409 && this.pages.length>1){
        this.restart()
        return this.refresh(read,identityChanged)
      }
      this.message='Het overzicht is tijdelijk niet beschikbaar.'+(this.checked?' De laatste controle blijft zichtbaar.':'')
    }finally{
      if(generation===this.generation)this.loading=false
    }
  }

  async decide(job:T, action:JobChange, send:(action:JobChange, body:Decision)=>Promise<{phase:string}>,
               confirm:(text:string)=>boolean, newKey:()=>string){
    if(this.pending || !this.viewer || !this.rows.includes(job))return
    if(action==='stop' && (!job.canStop || !confirm(stopPrompt(job))))return
    if(action==='archive' && !job.canArchive)return
    if(action==='release' && (this.view!=='jobs'||job.submitter!==this.viewer.id||!job.archived||
        job.phase!=='review'||job.released||!job.canRelease||!confirm(releasePrompt(job))))return
    if((action==='pause'||action==='resume') && (this.view!=='jobs'||job.submitter!==this.viewer.id||
        !(action==='pause'?job.canPause:job.canResume)))return
    const session=this.session
    const old=this.retry
    const body=old && old.action===action && old.body.job===job.job && old.body.revision===job.revision
      ? old.body : {job:job.job, revision:job.revision, key:newKey(), ...(action==='archive'?{archived:!job.archived}:{})}
    this.retry={action,body}
    this.generation++
    this.pending=true
    this.loading=false
    try{
      const result=await send(action,body)
      if(session!==this.session)return
      this.retry=null
      if(action==='release')return 'Reservering voor ‘'+job.destname+'’ vrijgegeven. Er is geen kopie gestart.'
      if(action==='archive'){
        if(!body.archived)return 'De opdracht is weer zichtbaar in het standaardoverzicht.'
        if(!this.archived && job.phase==='review' && !job.released && job.canReadReceipt &&
           this.view==='jobs' && job.submitter===this.viewer?.id)
          return 'Opdracht gearchiveerd. Vink ‘Gearchiveerde opdrachten tonen’ aan om te zien of je de reservering kunt vrijgeven.'
        return this.archived
          ? 'Opdracht gearchiveerd. Zet ‘Gearchiveerde opdrachten tonen’ uit om ze te verbergen.'
          : 'Opdracht gearchiveerd.'
      }
      if(action==='pause' && result.phase==='pausing')return 'Pauze aangevraagd. De lopende imports worden nog afgerond.'
      if(action==='resume' && ['requested','preparing'].includes(result.phase))return 'De kopie gaat verder vanaf de opgeslagen voortgang.'
      if(result.phase==='stopping')return 'Stopverzoek ontvangen. Reeds ingediende imports kunnen nog afronden.'
      return 'Huidige status van de opdracht · '+(phaseLabels[result.phase] || 'Onbekend')
    }finally{
      if(session===this.session)this.pending=false
    }
  }
}

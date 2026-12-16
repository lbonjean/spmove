export function libraryOptions(mode: string, limit: string | number | null) {
  if (mode !== 'history' && mode !== 'current') throw Error('Kies een revisiemodus.');
  const count = limit === '' || limit === null ? null : Number(limit);
  if (count !== null && (!Number.isSafeInteger(count) || count <= 0)) {
    throw Error('Vul een positief geheel aantal documenten in, of laat de limiet leeg.');
  }
  return {mode, limit: count};
}

export function volume(bytes: string | number | undefined) {
  const count = Number(bytes || 0);
  return count >= 1_000_000_000 ? (count / 1_000_000_000).toFixed(2) + ' GB' : (count / 1_000_000).toFixed(2) + ' MB';
}

const phases = [
  ['download', 'Download'], ['package', 'Bundelen'], ['prepared', 'Klaar voor import'],
  ['import', 'Upload'], ['status', 'SharePoint'], ['verify', 'Publicatie']
] as const
type PhaseTotals = {packages:number, files:number, bytes:number}
type Transfer = {stages:Record<typeof phases[number][0],PhaseTotals>,folderhold:boolean}

export type ProgressJob = {
  copyflow?: 'whole'|'folders'
  phase: string
  scopeformat?: string
  transfer?: Transfer
  stage?: string
  scanned?: string
  itemhint?: string
  scannedfolders?: string
  foldercount?: string
  selected?: string
  created?: string
  updated?: string
  writtenbytes?: string
  skipped?: string
  conflicted?: string
  previouslyclosed?: string
  failed?: string
  verification?: {checked:number,total:number,finished:number} | null
  uploading?: number
  packaging?: number
  flowpause?: 'shared'|'source'|'destination'
  submitted?: number
  importidle?: number
  importwait?: {
    seconds:number,event:'pending'|'JobQueued'|'JobStart'|'JobProgress'|'JobWarning'|'JobError'|'JobPostponed'
    delayed?:number,sinceEvent?:number,reportedFiles?:number,packageFiles?:number
  }
  awaitingverification?: number
  importactive?: string
  importlimit?: string
  importwaiting?: string
  downloaddepth?: string
  downloadfiles?: string
  downloadready?: string
  downloadempty?: string
  downloadsample?: string
  notebookfailed?: string
  reportedcauses?: string[]
  packageissue?: {stage:'download'|'package'|'import'|'preparing'|'service',reason:string,count:number}
  retryafter?: string
  lastchange?: string
  jobrate?: {documents:number,gb:number}
  hourrate?: {documents:number,gb:number}
  servicehour?: {confirmed:number,longestGap:number}
}

const number = new Intl.NumberFormat('nl-BE')
const speed = new Intl.NumberFormat('nl-BE', {maximumFractionDigits: 2})

export function publicationRate(job:ProgressJob) {
  if(!job.jobrate)return ''
  function format(rate:NonNullable<ProgressJob['jobrate']>){
    const gb=rate.gb>0 && rate.gb<0.01 ? '< 0,01' : speed.format(rate.gb)
    return gb+' GB/u · '+speed.format(rate.documents)+' documenten/min'
  }
  const hour=job.hourrate ? format(job.hourrate) : 'nog geen volledig meetuur'
  let text='Afgelopen uur · '+hour+'\nHele opdracht · '+format(job.jobrate)
  if(job.servicehour){
    const {confirmed,longestGap}=job.servicehour
    const coverage=Math.floor(confirmed*1000/3600)/10
    text+='\nUur tot de laatste bevestigde import · SharePoint actief gedurende minstens '+speed.format(coverage)+'%'
    if(longestGap)text+=' · langste periode zonder bevestigde activiteit '+number.format(longestGap)+' s'
  }
  return text
}

const count = (value?: string) => number.format(Number(value || 0))

export function transferRows(job:ProgressJob){
  if(job.phase!=='preparing' || !job.downloadsample || !job.transfer?.stages)return []
  const rows=[]
  let total=0
  for(const [key, title] of phases){
    const row=job.transfer.stages[key]
    if(!row || ![row.packages,row.files,row.bytes].every(n=>Number.isSafeInteger(n) && n>=0)
      || row.files<row.packages || row.files>249*row.packages || (!row.packages && row.bytes))return []
    total+=row.packages
    const size=row.bytes<1000 ? row.bytes+' B' : row.bytes<1_000_000 ? speed.format(row.bytes/1000)+' kB'
      : row.bytes<1_000_000_000 ? speed.format(row.bytes/1_000_000)+' MB' : speed.format(row.bytes/1_000_000_000)+' GB'
    rows.push({key,title,packages:row.packages,files:number.format(row.files),size})
  }
  return total && total<=16 ? rows : []
}
export function libraryProgress(job: ProgressJob) {
  const {phase} = job
  const total = Number(job.selected || 0)
  const terminal = phase === 'completed' || phase === 'preview'
  const inventory = phase === 'inventorying' || phase === 'inventory-requested'
  const active = inventory || phase === 'requested' || phase === 'preparing'
  if (phase==='paused' || phase==='pausing') {
    const done=[job.created, job.updated, job.skipped, job.conflicted, job.failed].reduce<number>((n,v)=>n+Number(v||0),0)
    return {heading:phase==='paused'?'Voortgang bij pauze':'Lopende imports afronden',
      detail:number.format(done)+(total>=done && total>0?' van '+number.format(total):'')+' documenten verwerkt',
      percent:total>0?Math.min(100,Math.floor(100*done/total)):null, active:false}
  }
  if (!terminal && !active) return null
  if (inventory && job.stage === 'folders' || phase === 'preparing' && job.stage === 'folders') {
    const folders = Number(job.foldercount || 0)
    const done = Number(job.scannedfolders || 0)
    return {heading: inventory ? 'Mapeigenschappen inventariseren' : 'Doelmappen voorbereiden',
      detail: count(job.scannedfolders) + ' van ' + count(job.foldercount) + ' mappen',
      percent: folders ? Math.min(100, Math.floor(100 * done / folders)) : null, active}
  }
  if (inventory && job.stage !== 'versions') {
    const folders = job.scannedfolders == null ? '' : ' · ' + count(job.scannedfolders) + ' mappen'
    const hint = job.scopeformat ? 0 : Number(job.itemhint || 0)
    const found = Number(job.scanned || 0) + Number(job.scannedfolders || 0)
    const usable = hint > 0 && found <= hint
    const suffix = usable ? ' · indicatie ' + number.format(hint) + ' items incl. mappen' : ''
    return {heading: phase === 'inventory-requested' ? 'Wachten op de inventarisatie' : 'Mapstructuur doorzoeken',
      detail: count(job.scanned) + ' documenten gevonden' + folders + suffix, percent: usable ? Math.min(99, Math.floor(100 * found / hint)) : null, active}
  }
  const done = inventory ? Number(job.scanned || 0) : phase === 'preview' ? total :
    [job.created, job.updated, job.skipped, job.conflicted, job.failed].reduce<number>((n,v) => n + Number(v || 0), 0)
  if (job.stage === 'sync') {
    const verification = job.verification
    if (phase === 'preparing' && verification && verification.total > 0) {
      const {checked,total,finished} = verification
      const publishing = checked === total
      const step = job.copyflow ? 'Plaatsing' : publishing ? 'Afhandeling' : 'Controle'
      const processed = publishing ? finished : checked
      return {heading: step + ' van actieve pakketten',
        detail: number.format(processed) + ' van ' + number.format(total) + ' documenten · hele opdracht ' + number.format(done) + ' verwerkt',
        percent: job.scopeformat ? null : Math.floor(100 * processed / total), active}
    }
    const heading = job.copyflow ? terminal ? 'Kopie verwerkt' : 'Kopie in uitvoering' :
      job.scopeformat ? terminal ? 'Selectie verwerkt' : 'Selectie synchroniseren' :
      terminal ? 'Synchronisatie verwerkt' : 'Synchronisatie in uitvoering'
    return {heading,
      detail: number.format(done) + ' documenten verwerkt', percent: terminal ? 100 : null, active}
  }
  const heading = inventory ? 'Versies inventariseren' : phase === 'preview' ? 'Inventarisatie voltooid' :
    phase === 'requested' ? 'Kopie in wachtrij' : phase === 'completed' ? 'Verwerking voltooid' : 'Kopie in uitvoering'
  const percent = terminal ? 100 : total > 0 ? Math.min(99, Math.floor(100 * done / total)) : null
  const detail = number.format(done) + (total >= done && job.selected != null ? ' van ' + number.format(total) : '') + ' documenten ' +
    (inventory || phase === 'preview' ? 'geïnventariseerd' : 'verwerkt')
  return {heading, detail, percent, active}
}

const causeLabels = new Map<string,string>([
  ['ExistingDestinationUnverified','Een bestaand doelbestand kon niet als identiek worden bevestigd.'],
  ['DestinationFolderConflict','De doelmap is geblokkeerd of het pad is al in gebruik.'],
  ['DestinationChangedBeforePublish','Het doel is gewijzigd of bezet geraakt vóór publicatie.'],
  ['SourceChangedSincePreview','De bron is gewijzigd sinds de inventarisatie.'],
  ['RevisionChanged','Een bronversie is gewijzigd tijdens de overdracht.'],
  ['IncompleteRevision','Een versie kon niet volledig worden gelezen.'],
  ['SourcePendingOperations','De bron verwerkt nog bewerkingen op een bestand.'],
  ['SourceMalwareFlag','De brondienst heeft een bestand als mogelijk schadelijk gemarkeerd.'],
  ['VersionSettingsIncompatible','De versie-instellingen van de doelbibliotheek zijn ongeschikt.'],
  ['PublishedIdentityMismatch','De identiteit van het gepubliceerde bestand wijkt af.'],
  ['PublishedVerificationMismatch','De controle na publicatie gaf een afwijking.'],
  ['mismatch','De verificatie gaf een afwijking.'],
  ['ImportErrors','SharePoint meldde fouten tijdens de import.'],
  ['FatalError','SharePoint heeft de import afgebroken.'],
  ['ImportStatusUnavailable','De importstatus kon niet worden vastgesteld.'],
  ['DispatchUnconfirmed','De indiening van een import is onbevestigd.'],
  ['HTTP403','Toegang geweigerd (HTTP 403).'],
  ['HTTP404','Onderdeel niet gevonden (HTTP 404).'],
  ['HTTP409','Conflict bij de aanvraag (HTTP 409).'],
  ['HTTP412','Een voorwaarde voor de wijziging was niet meer geldig (HTTP 412).'],
  ['HTTP423','Onderdeel vergrendeld (HTTP 423).']
])

export function reportedCauses(job: ProgressJob) {
  if (!Array.isArray(job.reportedcauses) || !(Number(job.failed)>0 || Number(job.conflicted)>0)) return []
  const labels = new Set<string>()
  for (const code of job.reportedcauses) {
    const text = causeLabels.get(code)
    if (text) labels.add(text)
  }
  return Array.from(labels)
}

export function failureDetail(job: ProgressJob) {
  const notes = Number(job.notebookfailed)
  const failed = Number(job.failed)
  if (!Number.isSafeInteger(failed) || failed <= 0) return ''
  const parts=[]
  if (Number.isSafeInteger(notes) && notes > 0 && notes <= failed)
    parts.push(`Mislukte bestanden · OneNote-onderdelen ${count(job.notebookfailed)} · Overige ${number.format(failed-notes)}`)
  const issue=job.packageissue
  if(issue && issue.count<=failed){
    const stage={download:'download',package:'pakketopbouw',import:'voorbereiding van de import',
      preparing:'voorbereiding',service:'SharePoint-import'}[issue.stage]
    parts.push(`Geregistreerde pakketfout bij ${stage} · ${issue.count} van de ${number.format(failed)} mislukkingen · ${issue.reason}`)
  }
  return parts.join('. ')
}

export function downloadDetail(job: ProgressJob) {
  if (job.phase !== 'preparing' || !job.downloadsample) return ''
  const depth = job.downloaddepth
  const queue = depth === '1' ? 'circa 1 bericht' : depth ? `circa ${count(depth)} berichten` : 'meting niet beschikbaar'
  const empty = depth === '0' && Number(job.downloadempty) >= 60
    ? ` · leeg bij metingen sinds ${Math.floor(Number(job.downloadempty)/60)} min` : ''
  const stamp = new Date(Number(job.downloadsample)*1000).toLocaleTimeString('nl-BE')
  const imports = job.importlimit ? ` · importpakketten in behandeling ${count(job.importactive)}/${count(job.importlimit)} · wachtend ${count(job.importwaiting)}` : ''
  const preparing = job.packaging ? ` · pakketten in opbouw ${job.packaging}` : ''
  const pause = job.flowpause==='source' ? ' Bronquotum laag bij deze meting. Nieuwe downloads wachten.'
    : job.flowpause==='destination' ? ' Doelquotum laag bij deze meting. Nieuwe imports en publicaties wachten.'
    : job.flowpause==='shared' ? ' Gedeelde wachttijd actief bij deze meting.' : ''
  const wait = job.importwait
  const delayed = job.submitted && wait?.delayed && Number.isInteger(wait.delayed) &&
    wait.delayed>1 && wait.delayed<=job.submitted && wait.seconds>=900
    ? ` Van de ${job.submitted} ingediende pakketten wachten er ${wait.delayed} al minstens 15 minuten op de eindstatus.` : ''
  const event = wait && {pending:'nog geen melding',JobQueued:'in de wachtrij',JobStart:'gestart',JobPostponed:'uitgesteld',
    JobProgress:'voortgang gemeld',JobWarning:'waarschuwing',JobError:'fout gemeld'}[wait.event]
  const age = wait?.sinceEvent
  const since = wait && wait.event!=='pending' && age!==undefined && Number.isSafeInteger(age) && age>=0 && age<=wait.seconds
    ? ' · ontvangen '+(age<60 ? 'minder dan 1 min' : Math.floor(age/60)+' min')+' geleden' : ''
  const seen=wait?.reportedFiles, total=wait?.packageFiles
  const progress = since && wait?.event==='JobProgress' && seen!==undefined && total!==undefined &&
    Number.isSafeInteger(seen) && Number.isSafeInteger(total) && seen>=0 && seen<=total && total>0 && total<=249
    ? ` (${seen} van ${total} bestanden volgens SharePoint)` : ''
  const delay = job.submitted && wait && wait.seconds>=120 && event
    ? ` Oudste ingediende pakket wacht ${Math.floor(wait.seconds/60)} min op de eindstatus. Laatste SharePoint-melding · ${event}${progress}${since}.` : ''
  const idle = job.importactive==='0' && Number(job.importwaiting)>0 && !job.submitted && !job.uploading &&
    job.importidle && job.importidle>=60
    ? ` Er staan pakketten klaar. Sinds ${Math.floor(job.importidle/60)} min is bij de metingen geen actieve import gemeld.` : ''
  const meter = `Downloadwachtrij (alle opdrachten) · ${queue}${empty} · gemeten om ${stamp}.`
  const detail = transferRows(job).length ? '' : ` Deze opdracht · in downloadfase ${count(job.downloadfiles)} documenten${preparing} · klaar voor import ${count(job.downloadready)} documenten${imports}`
  return meter+detail+pause+delayed+delay+idle
}

export type Limits = {download:number,upload:number,revision?:string,sampling?:boolean,trustImport?:boolean}
export function transferLimits({download,upload,sampling,trustImport}:Limits){
  if(!Number.isInteger(download)||download<1||download>8||!Number.isInteger(upload)||upload<1||upload>10)
    throw Error('Kies 1 tot 8 downloadpakketten en 1 tot 10 uploadpakketten.')
  if(trustImport===true)return {download,upload,trustImport}
  return sampling===true?{download,upload,sampling}:{download,upload}
}

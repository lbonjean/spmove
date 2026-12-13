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

export type ProgressJob = {
  phase: string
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
  failed?: string
  verification?: {checked:number,total:number,finished:number} | null
  importactive?: string
  importlimit?: string
  importwaiting?: string
  downloaddepth?: string
  downloadfiles?: string
  downloadready?: string
  downloadempty?: string
  downloadsample?: string
  notebookfailed?: string
  retryafter?: string
  lastchange?: string
}

const number = new Intl.NumberFormat('nl-BE')
const speed = new Intl.NumberFormat('nl-BE', {maximumFractionDigits: 2})

export function publicationMeter() {
  const samples: {at:number, docs:number, bytes:number}[] = []
  return (job:ProgressJob, at:number) => {
    const values=[job.created,job.updated,job.writtenbytes]
    if (job.phase!=='preparing' || !at || values.some(v=>v==null || !/^\d+$/.test(v) || !Number.isSafeInteger(Number(v)))) {
      samples.length=0
      return ''
    }
    const docs=Number(job.created)+Number(job.updated), bytes=Number(job.writtenbytes)
    const last=samples[samples.length-1]
    if (last && (at<last.at || at-last.at>90000 || docs<last.docs || bytes<last.bytes)) samples.length=0
    while (samples.length && at-samples[0].at>300000) samples.shift()
    samples.push({at,docs,bytes})
    const first=samples[0], seconds=(at-first.at)/1000
    if (seconds<60) return 'Kopieersnelheid beschikbaar na één minuut meten.'
    const perMinute=(docs-first.docs)*60/seconds
    const perHour=(bytes-first.bytes)*3600/seconds/1e9
    const volume=perHour>0 && perHour<0.01 ? '< 0,01' : speed.format(perHour)
    return speed.format(perMinute)+' documenten/min · '+volume+' GB/u · gemiddelde over '+Math.round(seconds)+' s'
  }
}

const count = (value?: string) => number.format(Number(value || 0))
export function libraryProgress(job: ProgressJob) {
  const {phase} = job
  const total = Number(job.selected || 0)
  const terminal = phase === 'completed' || phase === 'preview'
  const inventory = phase === 'inventorying' || phase === 'inventory-requested'
  const active = inventory || phase === 'requested' || phase === 'preparing'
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
    const hint = Number(job.itemhint || 0)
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
      const step = publishing ? 'Afhandeling' : 'Controle'
      const processed = publishing ? finished : checked
      return {heading: step + ' van actieve pakketten',
        detail: number.format(processed) + ' van ' + number.format(total) + ' documenten · hele opdracht ' + number.format(done) + ' verwerkt',
        percent: Math.floor(100 * processed / total), active}
    }
    return {heading: terminal ? 'Synchronisatie verwerkt' : 'Synchronisatie in uitvoering',
      detail: number.format(done) + ' documenten verwerkt', percent: terminal ? 100 : null, active}
  }
  const heading = inventory ? 'Versies inventariseren' : phase === 'preview' ? 'Inventarisatie voltooid' :
    phase === 'requested' ? 'Kopie in wachtrij' : phase === 'completed' ? 'Verwerking voltooid' : 'Kopie in uitvoering'
  const percent = terminal ? 100 : total > 0 ? Math.min(99, Math.floor(100 * done / total)) : null
  const detail = number.format(done) + ' van ' + number.format(total) + ' documenten ' +
    (inventory || phase === 'preview' ? 'geïnventariseerd' : 'verwerkt')
  return {heading, detail, percent, active}
}

export function failureDetail(job: ProgressJob) {
  const notes = Number(job.notebookfailed)
  const failed = Number(job.failed)
  if (!Number.isSafeInteger(notes) || !Number.isSafeInteger(failed) || notes <= 0 || notes > failed) return ''
  return `Mislukte bestanden · OneNote-onderdelen ${count(job.notebookfailed)} · Overige ${number.format(failed-notes)}`
}

export function downloadDetail(job: ProgressJob) {
  if (job.phase !== 'preparing' || !job.downloadsample) return ''
  const depth = job.downloaddepth
  const queue = depth === '1' ? 'circa 1 bericht' : depth ? `circa ${count(depth)} berichten` : 'meting niet beschikbaar'
  const empty = depth === '0' && Number(job.downloadempty) >= 60
    ? ` · leeg bij metingen sinds ${Math.floor(Number(job.downloadempty)/60)} min` : ''
  const stamp = new Date(Number(job.downloadsample)*1000).toLocaleTimeString('nl-BE')
  const imports = job.importlimit ? ` · importpakketten in behandeling ${count(job.importactive)}/${count(job.importlimit)} · wachtend ${count(job.importwaiting)}` : ''
  return `Downloadwachtrij (alle opdrachten) · ${queue}${empty} · gemeten om ${stamp}. Deze opdracht · in downloadfase ${count(job.downloadfiles)} documenten · klaar voor import ${count(job.downloadready)} documenten${imports}`
}

export type Limits = {download:number,upload:number,revision?:string,sampling?:boolean}
export function transferLimits({download,upload,sampling}:Limits){
  if(!Number.isInteger(download)||download<1||download>8||!Number.isInteger(upload)||upload<1||upload>10)
    throw Error('Kies 1 tot 8 downloadpakketten en 1 tot 10 uploadpakketten.')
  return sampling===true?{download,upload,sampling}:{download,upload}
}

/** A folder's loaded pages are disposable. The caller owns the selection. */
export type Entry = {
  drive:string, id:string, kind:'folder'|'file', ancestors:string[], path:string[]
}
export type Rule = Entry & {include:boolean}
export type Mode = 'current'|'history'
export type Profile = {id:string, revision:number, name:string, edit:string, rules:Rule[], eligible:Mode[]}
export type Summary = Pick<Profile,'id'|'revision'|'name'>
export type Selection = {rules:Rule[], profile?:Profile}
export type Checked = 'checked'|'mixed'|'unchecked'
export type SelectionApi = (action:string, data:object, signal:AbortSignal)=>Promise<unknown>
type ApiError = Error & {status:number, signInSide?:string, operation?:string, retryAfter?:number, expired?:boolean}

export function apiError(error:unknown) {
  if (error instanceof Error && 'status' in error && typeof error.status==='number') return error as ApiError
}

function summary(value:Summary) {
  return value && typeof value.id==='string' && value.id && typeof value.name==='string' && value.name
    && Number.isSafeInteger(value.revision) && value.revision>0
}

export function profileList(value:unknown):Summary[] {
  const rows = (value as {profiles:Summary[]})?.profiles
  if (!Array.isArray(rows) || !rows.every(summary)) throw new Error()
  return rows
}

export function readProfile(value:unknown, drive:string, expected?:string):Profile {
  const saved = value as Profile
  if (!summary(saved) || expected && saved.id!==expected || typeof saved.edit!=='string' || !saved.edit
      || !Array.isArray(saved.eligible) || saved.eligible.some(mode=>mode!=='current' && mode!=='history')
      || !Array.isArray(saved.rules) || saved.rules.length>256 || !saved.rules.some(rule=>rule.include===true)
      || saved.rules.some(rule=>rule.drive!==drive || !identity(rule.id) || !kind(rule.kind)
        || typeof rule.include!=='boolean' || !Array.isArray(rule.path) || !Array.isArray(rule.ancestors)
        || rule.path.length!==rule.ancestors.length || !rule.path.every(component) || !rule.ancestors.every(identity))
      || new Set(saved.rules.map(rule=>rule.id)).size!==saved.rules.length) throw new Error()
  return saved
}

function choices(rules:Rule[]) {
  return JSON.stringify(rules.map(({drive,id,kind,ancestors,path,include})=>[drive,id,kind,ancestors,path,include]))
}

export function dirty(selection:Selection) {
  return !!selection.profile && choices(selection.rules)!==choices(selection.profile.rules)
}

export function ready(selection:Selection, action:string, mode:Mode) {
  return selection.rules.some(rule=>rule.include) && !dirty(selection) &&
    (action!=='changes' || !!selection.profile?.eligible.includes(mode))
}

export function selectionRequest(selection:Selection|null, action:string, mode:Mode) {
  if (!selection) return {}
  if (!ready(selection,action,mode)) throw new Error('Controleer je selectie en de wijzigingspunten van je profiel.')
  const {rules,profile} = selection
  const scope = {format:1,rules}
  if (!profile) return {scope}
  const ref = {id:profile.id,revision:profile.revision}
  return {scope:{...scope,profile:action==='changes'?{...ref,mode}:ref}}
}

/** Match immutable IDs. Loaded siblings play no part in inheritance. */
export function selectionIndex(rules:Rule[]) {
  const choices = new Map(rules.map(rule=>[rule.id,rule.include]))
  const mixed = new Set(rules.flatMap(rule=>rule.ancestors))
  const inherited = (entry:Entry)=>{
    for (let i=entry.ancestors.length-1;i>=0;i--) {
      const choice = choices.get(entry.ancestors[i])
      if (choice!==undefined) return choice
    }
    return false
  }
  function state(entry:Entry):Checked {
    if (mixed.has(entry.id)) return 'mixed'
    return (choices.get(entry.id) ?? inherited(entry)) ? 'checked' : 'unchecked'
  }
  return {state,inherited}
}

export function choose(rules:Rule[],entry:Entry,include:boolean):Rule[] {
  const kept = rules.filter(rule=>rule.id!==entry.id && !rule.ancestors.includes(entry.id))
  if (selectionIndex(kept).inherited(entry)!==include) kept.push({...entry,include})
  return kept.sort((a,b)=>a.ancestors.length-b.ancestors.length || (a.id<b.id ? -1 : a.id>b.id ? 1 : 0))
}
type Child = Pick<Entry,'id'|'kind'> & {name:string, childCount?:number}
export type Page = {parent:string, items:Child[], page?:string}
type Loader = (parent:string|null, page:string|undefined, signal:AbortSignal)=>Promise<unknown>
export type Folder = {
  entry:Entry, rows:Entry[], page?:string, request?:AbortController, cropped?:boolean,
  error?:string, retryAt?:number, expired?:boolean
}

export class PageError extends Error {
  constructor(message:string, public retryAfter=0, public expired=false) {
    super(message)
  }
}

export function key(entry:Entry) {
  return entry.path.length ? 'item-'+entry.id : 'root'
}

function identity(value:string) {
  return typeof value==='string' && /^[a-zA-Z0-9_!.-]{1,256}$/.test(value) && value!=='.' && value!=='..'
}

function component(value:string) {
  return typeof value==='string' && value.length>0 && value!=='.' && value!=='..' && !/[/\\\x00-\x1f]/.test(value)
}

function kind(value:string) {
  return value==='file' || value==='folder'
}

export class FolderBrowser {
  folders = new Map<string,Folder>()
  root:Entry
  private delays = new Map<string,number>()

  constructor(drive:string, private read:Loader) {
    this.root = {drive,id:'',kind:'folder',ancestors:[],path:[]}
  }

  close(entry:Entry) {
    let removed = 0
    for (const [id,folder] of this.folders) {
      if (id===key(entry) || folder.entry.ancestors.includes(entry.id)) {
        folder.request?.abort()
        if (folder.retryAt && folder.retryAt>Date.now()) this.delays.set(id,folder.retryAt)
        this.folders.delete(id)
        removed += folder.rows.length
      }
    }
    return removed
  }

  clear() {
    for (const folder of this.folders.values()) folder.request?.abort()
    this.folders.clear()
    this.delays.clear()
    this.root = {...this.root,id:''}
  }

  private trim(entry:Entry) {
    // Drop old branches first. For a very deep path retain the open chain,
    // collapsing siblings into a link back to that folder's first page.
    let remaining = 1200
    for (const folder of this.folders.values()) remaining -= folder.rows.length
    const path = new Set([...entry.ancestors,entry.id])
    for (const folder of this.folders.values()) {
      if (remaining>=0) return
      if (!path.has(folder.entry.id)) remaining += this.close(folder.entry)
    }
    for (const [id,folder] of this.folders) {
      if (remaining>=0 || id===key(entry)) break
      const keep = folder.rows.filter(row=>path.has(row.id))
      if (keep.length===folder.rows.length) continue
      remaining += folder.rows.length-keep.length
      // An in-flight continuation still holds the old siblings in its closure.
      folder.request?.abort()
      this.folders.set(id,{...folder,request:undefined,rows:keep,cropped:true,page:undefined})
    }
  }

  async load(entry:Entry, restart=false) {
    const id = key(entry)
    if (entry.kind!=='folder' || entry.drive!==this.root.drive) return
    if (id==='root') {
      if (this.root.id!==entry.id) return
    } else {
      const parent = entry.ancestors.length===1 ? 'root' : 'item-'+entry.ancestors.at(-1)
      if (!this.folders.get(parent)?.rows.some(row=>row.id===entry.id)) return
    }
    const current = this.folders.get(id)
    if (current?.request || (current?.retryAt || 0)>Date.now()) return
    for (const [folder,until] of this.delays) if (until<=Date.now()) this.delays.delete(folder)
    if (this.delays.has(id)) {
      this.folders.set(id,{entry,rows:[],error:'SharePoint is tijdelijk bezet.',retryAt:this.delays.get(id)})
      return
    }
    if (restart || current?.expired) this.close(entry)
    const folder = this.folders.get(id) || {entry,rows:[]}
    if (folder.rows.length && !folder.page) return
    const request = new AbortController()
    this.folders.set(id,{...folder,request,error:undefined})
    try {
      const result = await this.read(entry.id || null,folder.page,request.signal) as Page
      if (request.signal.aborted || this.folders.get(id)?.request!==request) return
      if (!identity(result?.parent) || entry.id && entry.id!==result.parent || !Array.isArray(result.items)
          || result.items.length>100 || result.page!==undefined && (typeof result.page!=='string'
            || !result.page || result.page===folder.page)) throw new PageError('De bronmap is gewijzigd.',0,true)
      if (id==='root') entry = {...entry,id:result.parent}
      const ancestors = [...entry.ancestors,entry.id]
      const ids = new Set(ancestors)
      for (const visible of this.folders.values()) for (const row of visible.rows) ids.add(row.id)
      const rows = [...folder.rows]
      for (const child of result.items) {
        if (!identity(child?.id) || !component(child.name) || !kind(child.kind) || ids.has(child.id))
          throw new PageError('De map is gewijzigd. Laad de map opnieuw.',0,true)
        ids.add(child.id)
        rows.push({drive:entry.drive,id:child.id,kind:child.kind,ancestors,path:[...entry.path,child.name]})
      }
      if (id==='root') this.root = entry
      const cropped = folder.cropped || rows.length>300
      if (rows.length>300) {
        for (const old of rows.splice(0,rows.length-300)) if (this.folders.has(key(old))) this.close(old)
      }
      this.folders.set(id,{entry,rows,page:result.page,cropped})
      this.trim(entry)
    } catch (error) {
      if (request.signal.aborted || this.folders.get(id)?.request!==request) return
      const failure = error instanceof PageError ? error : new PageError('De map laden is mislukt.')
      this.folders.set(id,{...folder,error:failure.message,expired:failure.expired,
        retryAt:Date.now()+failure.retryAfter*1000})
    }
  }
}

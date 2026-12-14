/** A folder's loaded pages are disposable. The caller owns the selection. */
export type Entry = {
  drive:string, id:string, kind:'folder'|'file', ancestors:string[], path:string[]
}
export type Rule = Entry & {include:boolean}
export type Mode = 'current'|'history'
export type Profile = {id:string, revision:number, name:string, edit:string, rules:Rule[], eligible:Mode[]}
export type Selection = {rules:Rule[], profile?:Profile}
export type Checked = 'checked'|'mixed'|'unchecked'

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
type Loader = (parent:string|null, page:string|undefined, signal:AbortSignal)=>Promise<Page>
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

export class FolderBrowser {
  folders = new Map<string,Folder>()
  root:Entry
  private delays = new Map<string,number>()

  constructor(drive:string, private read:Loader) {
    this.root = {drive,id:'',kind:'folder',ancestors:[],path:[]}
  }

  close(entry:Entry) {
    for (const [id,folder] of this.folders) {
      if (id===key(entry) || folder.entry.ancestors.includes(entry.id)) {
        folder.request?.abort()
        if (folder.retryAt && folder.retryAt>Date.now()) this.delays.set(id,folder.retryAt)
        this.folders.delete(id)
      }
    }
  }

  clear() {
    for (const folder of this.folders.values()) folder.request?.abort()
    this.folders.clear()
    this.delays.clear()
  }

  private trim(entry:Entry) {
    // Drop old branches first. For a very deep path retain the open chain,
    // collapsing siblings into a link back to that folder's first page.
    let remaining = 1200
    for (const folder of this.folders.values()) remaining -= folder.rows.length
    const path = [...entry.ancestors,entry.id]
    for (const [id,folder] of this.folders) {
      if (remaining>=0) break
      if (id===key(entry)) continue
      const keep = folder.rows.filter(row=>path.includes(row.id))
      remaining += folder.rows.length-keep.length
      if (path.includes(folder.entry.id)) {
        this.folders.set(id,{...folder,rows:keep,cropped:true})
      } else {
        this.close(folder.entry)
      }
    }
  }

  async load(entry:Entry, restart=false) {
    const id = key(entry)
    if (entry.kind!=='folder') return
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
      const result = await this.read(entry.id || null,folder.page,request.signal)
      if (request.signal.aborted || this.folders.get(id)?.request!==request) return
      if (!result.parent || entry.id && entry.id!==result.parent || !Array.isArray(result.items)
          || result.items.length>100) throw new PageError('De bronmap is gewijzigd.',0,true)
      if (id==='root') entry = this.root = {...entry,id:result.parent}
      const ancestors = [...entry.ancestors,entry.id]
      const ids = new Set([...ancestors,...folder.rows.map(row=>row.id)])
      const rows = [...folder.rows]
      for (const child of result.items) {
        if (ids.has(child.id)) throw new PageError('De map is gewijzigd. Laad de map opnieuw.',0,true)
        ids.add(child.id)
        rows.push({drive:entry.drive,id:child.id,kind:child.kind,ancestors,path:[...entry.path,child.name]})
      }
      const cropped = folder.cropped || rows.length>300
      if (rows.length>300) {
        for (const old of rows.splice(0,rows.length-300)) this.close(old)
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

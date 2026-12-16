export type DestinationFolder = {id:string, path:string}
export type DestinationLibrary = {id:string, name:string}
export type FolderRow = DestinationLibrary & {kind:'folder'}
export type FolderPage = {parent:string, items:FolderRow[], page?:string}

export class DestinationReplyError extends Error {}

const identity = (value:unknown):value is string =>
  typeof value==='string' && /^[a-zA-Z0-9_!.-]{1,256}$/.test(value) && value!=='.' && value!=='..'

function leaf(value:unknown):value is string {
  return typeof value==='string' && value.length>0 && value!=='.' && value!=='..' && !/[\\/\x00-\x1f]/.test(value)
}

export function targetFields(target?:DestinationFolder) {
  return target ? {target:{id:target.id,path:target.path}} : {}
}

export function descend(trail:DestinationFolder[], item:DestinationLibrary) {
  if(!identity(item.id) || !leaf(item.name) || trail.some(f=>f.id===item.id))throw new DestinationReplyError('Open de doelmap opnieuw.')
  const base=trail.at(-1)?.path
  return [...trail,{id:item.id,path:base ? base+'/'+item.name : item.name}]
}

export function readFolders(value:unknown, trail:DestinationFolder[], previous?:FolderPage):FolderPage {
  const page=value as FolderPage
  const expected=trail.at(-1)?.id || previous?.parent
  const invalid=()=>new DestinationReplyError('De doelmap is intussen gewijzigd. Vernieuw de lijst.')
  if(!identity(page?.parent) || expected && expected!==page.parent || !Array.isArray(page.items)
    || page.items.length>100 || page.page!==undefined && (typeof page.page!=='string' || !/^[a-f0-9]{64}$/.test(page.page) || page.page===previous?.page))
    throw invalid()
  const seen=new Set([page.parent,...trail.map(f=>f.id),...(previous?.items||[]).map(r=>r.id)])
  const items=page.items.map(row=>{
    if(row?.kind!=='folder' || !leaf(row.name) || !identity(row.id) || seen.has(row.id))throw invalid()
    seen.add(row.id)
    return {id:row.id,name:row.name,kind:row.kind}
  })
  return {parent:page.parent,items:[...(previous?.items||[]),...items],page:page.page}
}

export function createdLibrary(value:unknown, name:string, existing:DestinationLibrary[]) {
  const library=(value as {library:DestinationLibrary})?.library
  if(!identity(library?.id) || library.name!==name || existing.some(item=>item.id===library.id))
    throw new DestinationReplyError('Vernieuw de bibliotheken en controleer de nieuwe naam.')
  return {id:library.id,name:library.name}
}

export function createdFolder(value:unknown, name:string, trail:DestinationFolder[]) {
  const target=(value as {target:DestinationFolder})?.target
  if(!identity(target?.id))throw new DestinationReplyError('Vernieuw de doelmap en controleer de nieuwe naam.')
  const next=descend(trail,{id:target.id,name})
  if(next.at(-1)?.path!==target.path)throw new DestinationReplyError('Vernieuw de doelmap en controleer het pad.')
  return next
}

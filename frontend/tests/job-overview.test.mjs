import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import ts from 'typescript'

const source=readFileSync(new URL('../src/job-overview.ts',import.meta.url),'utf8')
const code=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ES2022,target:ts.ScriptTarget.ES2022}}).outputText
const {Jobs, stopPrompt, phaseLabel, stopLabel, reviewMessage}=await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'))

const user={id:'a',tenant:'tenant',instance:'one',label:'Operator A',administrator:false}
const userB={...user,id:'b',label:'Operator B'}
const admin={...user,id:'c',label:'Administrator',administrator:true}
const demo={job:'abc',phase:'preparing',submitter:user.id,submitterLabel:user.label,
  sourcename:'Bron',destname:'Doel',lastchange:'2026-01-19T13:00:00Z',canStop:true,revision:0,archived:false}
const archive={...demo,phase:'completed',canStop:false,canArchive:true}
const op=()=>{}
function page(viewer, jobs=[], extra={}){
  return {viewer,jobs,view:'jobs',total:jobs.length,filters:{},continuation:null,...extra}
}
const all={view:'all-jobs',filters:{source:[{value:'Bron',label:'Bron'}]}}
function storage(){
  const data=new Map()
  return {data,getItem:key=>data.get(key),setItem:(key,value)=>data.set(key,value)}
}
function delayed(){
  let finish
  const promise=new Promise(resolve=>{finish=resolve})
  return {promise,finish}
}

test('operator only sees own work, with active jobs first and no shared filters', async()=>{
  const jobs=new Jobs()
  await jobs.refresh(async()=>page(user,[{...archive,job:'final',lastchange:'2026-02-01T10:00:00Z'},
    {...demo,phase:'preview',job:'preview'},demo],all.filters),op)
  assert.deepEqual(jobs.rows.map(row=>row.job),['abc','preview','final'])
  assert.deepEqual(jobs.options,{})
  assert.equal(jobs.switchView('all-jobs'),false)
  jobs.filter('submitter','b')
  assert.deepEqual(jobs.filters,{})
  await jobs.refresh(async()=>page(user,[{...demo,submitter:'b'}]),op)
  assert.deepEqual(jobs.rows,[])
  assert.equal(jobs.viewer,null)
})

test('only visible view refreshes and stale responses cannot undo a filter change',async()=>{
  const jobs=new Jobs()
  const endpoints=[]
  const pending=delayed()
  await jobs.refresh(async url=>{endpoints.push(url);return page(admin)},op)
  jobs.switchView('all-jobs')
  const old=jobs.refresh(async url=>{endpoints.push(url);return pending.promise},op)
  jobs.filter('source','Bron')
  jobs.filter('destination','Doel & Plan')
  jobs.filter('status','preparing')
  jobs.filter('submitter','a')
  const read=async url=>{endpoints.push(url);return page(admin,[demo],all)}
  await jobs.refresh(read,op)
  pending.finish(page(admin,[{...demo,job:'late'}],all))
  await old
  await jobs.refresh(read,op)
  assert.equal(jobs.rows[0].job,demo.job)
  const filtered='all-jobs?submitter=a&status=preparing&source=Bron&destination=Doel+%26+Plan'
  assert.deepEqual(endpoints,['jobs','all-jobs',filtered,filtered])
  jobs.archiveFilter(true)
  await jobs.refresh(read,op)
  assert.equal(endpoints.at(-1),filtered.replace('?','?archived=true&'))
  jobs.switchView('jobs')
  await jobs.refresh(async url=>{endpoints.push(url);return page(admin)},op)
  assert.equal(endpoints.at(-1),'jobs?archived=true')
  assert.deepEqual(jobs.options,{})
})

test('archive visibility persists as a boolean per user and installation only',async()=>{
  const store=storage(), jobs=new Jobs(store)
  await jobs.refresh(async()=>page(user),op)
  assert.equal(jobs.archived,false)
  jobs.archiveFilter(true)
  assert.deepEqual([...store.data.values()],['true'])
  const calls=[]
  let cleared=0
  for(const viewer of [userB,{...user,instance:'another'},user]){
    await jobs.refresh(async url=>{calls.push(url);return page(viewer)},()=>cleared++)
    assert.equal(jobs.archived,viewer===user)
  }
  assert.equal(cleared,3)
  assert.equal(calls.at(-1),'jobs?archived=true')
  const reloaded=new Jobs(store)
  await reloaded.refresh(async()=>page(user),op)
  assert.equal(reloaded.archived,true)
  const denied=new Jobs({getItem(){throw Error()},setItem(){throw Error()}})
  await denied.refresh(async()=>page(user),op)
  denied.archiveFilter(true)
  assert.equal(denied.archived,true)
})

test('switching operator or losing the role clears privileged rows before loading the personal list',async()=>{
  for(const kind of ['change','lost','logout']){
    const jobs=new Jobs(), stale=delayed()
    let resets=0
    await jobs.refresh(async()=>page(admin),op)
    jobs.switchView('all-jobs')
    jobs.filter('source','Bron')
    await jobs.refresh(async()=>page(admin,[demo],all),op)
    const previous=jobs.refresh(async()=>stale.promise,op)
    const read=async path=>{
      if(kind==='logout')throw {status:401}
      if(path.startsWith('all-jobs')){
        if(kind==='lost')throw {status:403}
        return page(userB,[demo],all)
      }
      assert.equal(path,'jobs')
      return page(userB)
    }
    await jobs.refresh(read,()=>resets++)
    stale.finish(page(admin,[demo],all))
    await previous
    assert.ok(resets>=1)
    assert.equal(jobs.view,'jobs')
    assert.deepEqual(jobs.rows,[])
    assert.deepEqual(jobs.filters,{})
    assert.deepEqual(jobs.options,{})
    assert.equal(jobs.viewer?.id,kind==='logout'?undefined:'b')
  }
})

test('late response after logout cannot restore access and temporary errors retain last good refresh',async()=>{
  const jobs=new Jobs(), stale=delayed()
  await jobs.refresh(async()=>page(user,[demo]),op)
  const stamp=jobs.checked
  await jobs.refresh(async()=>{throw {status:503}},op)
  assert.equal(jobs.checked,stamp)
  assert.match(jobs.message,/tijdelijk/)
  assert.equal(jobs.rows[0],demo)
  const work=jobs.refresh(()=>stale.promise,op)
  jobs.reset()
  stale.finish(page(user,[demo]))
  await work
  assert.deepEqual(jobs.rows,[])
  assert.equal(jobs.checked,0)
})

test('stale continuations return to the first page without losing filters',async()=>{
  const jobs=new Jobs()
  await jobs.refresh(async()=>page(admin),op)
  jobs.switchView('all-jobs')
  jobs.filter('source','Bron')
  await jobs.refresh(async()=>page(admin,[demo],{...all,continuation:'next'}),op)
  jobs.page(true)
  const calls=[]
  await jobs.refresh(async path=>{
    calls.push(path)
    if(path.endsWith('continuation=next'))throw {status:409}
    return page(admin,[demo],all)
  },op)
  assert.deepEqual(calls,['all-jobs?source=Bron&continuation=next','all-jobs?source=Bron'])
  assert.equal(jobs.pages.length,1)
})

test('stop identifies owner, describes unfinished imports and dismissing sends nothing',async()=>{
  const jobs=new Jobs()
  await jobs.refresh(async()=>page(user,[demo]),op)
  assert.match(stopPrompt(demo),/Operator A/)
  assert.match(stopPrompt(demo),/abc/)
  assert.match(stopPrompt(demo),/imports nog afronden/)
  assert.equal(stopLabel({...demo,phase:'preview'}),'Preview sluiten')
  assert.equal(stopLabel({...demo,phase:'inventorying'}),'Inventarisatie afbreken')
  assert.equal(phaseLabel({...demo,phase:'stopping'}),'Wordt gestopt')
  assert.equal(phaseLabel({...demo,phase:'stopped'}),'Gestopt')
  assert.equal(phaseLabel({...demo,phase:'review'}),'Handmatige controle nodig')
  assert.equal(phaseLabel({...demo,phase:'cancelled',selected:'45'}),'Inventarisatie afgebroken')
  assert.equal(phaseLabel({...demo,phase:'cancelled',previewClosed:true}),'Preview gesloten')
  await jobs.decide(demo,'stop',assert.fail,()=>false,assert.fail)
  assert.equal(jobs.pending,false)
  const delayedAction=delayed()
  const first=jobs.decide(demo,'stop',()=>delayedAction.promise,()=>true,()=>'key')
  await jobs.decide(demo,'stop',assert.fail,assert.fail,assert.fail)
  delayedAction.finish({phase:'stopping'})
  assert.match(await first,/Stopverzoek/)
})

test('a late decision response after switching accounts cannot restore prior state',async()=>{
  const jobs=new Jobs(), result=delayed()
  await jobs.refresh(async()=>page(user,[demo]),op)
  const request=jobs.decide(demo,'stop',()=>result.promise,()=>true,()=>'key')
  await jobs.refresh(async()=>page(userB),op)
  result.finish({phase:'stopping'})
  assert.equal(await request,undefined)
  assert.equal(jobs.pending,false)
  assert.equal(jobs.viewer.id,userB.id)
  assert.deepEqual(jobs.rows,[])
})

test('release requires a confirmed archived review in the owner view and shares no reservation key',async()=>{
  const review={...archive,phase:'review',archived:true,canRelease:true,revision:7}
  assert.match(reviewMessage(review),/hele doelbibliotheek/)
  assert.match(reviewMessage({...review,released:true}),/geen bestanden meer plaatsen/)
  const jobs=new Jobs()
  await jobs.refresh(async()=>page(user,[review]),op)
  await jobs.decide(review,'release',assert.fail,prompt=>{
    assert.match(prompt,/definitief/)
    assert.match(prompt,/Doel/)
    assert.match(prompt,/abc/)
    return false
  },assert.fail)
  const result=await jobs.decide(review,'release',async(action,body)=>{
    assert.deepEqual([action,body],['release',{job:'abc',key:'once',revision:7}])
    return {phase:'review'}
  },()=>true,()=>'once')
  assert.match(result,/vrijgegeven/)
  for(const delta of [{archived:false},{released:true},{phase:'preparing'},{canRelease:false}]){
    const row={...review,...delta}
    await jobs.refresh(async()=>page(user,[row]),op)
    await jobs.decide(row,'release',assert.fail,assert.fail,assert.fail)
  }
  await jobs.refresh(async()=>page(admin),op)
  jobs.switchView('all-jobs')
  await jobs.refresh(async()=>page(admin,[review],all),op)
  await jobs.decide(review,'release',assert.fail,assert.fail,assert.fail)
})

test('manual review explains the shared archive without promising settlement or release',async()=>{
  const review={...archive,phase:'review'}
  const fresh=new Jobs()
  const held={...review,canReadReceipt:true}
  await fresh.refresh(async()=>page(user,[held]),op)
  assert.match(await fresh.decide(held,'archive',async()=>({phase:'review'}),assert.fail,()=>'key'),
    /Gearchiveerde opdrachten tonen.*reservering/)
  assert.match(reviewMessage(review),/Archiveren.*iedereen/)
  assert.match(reviewMessage(review),/reservering/)
  assert.match(reviewMessage({...review,archived:true}),/Uit archief halen/)
  assert.match(reviewMessage({...review,phase:'indeterminate',canArchive:false}),/nog niet beschikbaar/)
  assert.equal(reviewMessage(demo),'')
  const jobs=new Jobs()
  await jobs.refresh(async()=>page(user,[review]),op)
  jobs.archiveFilter(true)
  await jobs.refresh(async()=>page(user,[review]),op)
  const send=async(action,body)=>{
    assert.deepEqual([action,body],['archive',{job:'abc',key:'once',revision:0,archived:true}])
    return {phase:'review'}
  }
  assert.match(await jobs.decide(review,'archive',send,assert.fail,()=>'once'),/Gearchiveerde opdrachten tonen/)
  const blocked={...review,canArchive:false}
  await jobs.refresh(async()=>page(user,[blocked]),op)
  await jobs.decide(blocked,'archive',assert.fail,assert.fail,assert.fail)
})

test('archive operations send explicit desired state and reuse keys across a lost response',async()=>{
  const jobs=new Jobs()
  await jobs.refresh(async()=>page(user,[archive]),op)
  const calls=[]
  const send=async (action,body)=>{
    calls.push([action,body])
    if(calls.length===1)throw Error('lost')
    return {phase:'completed'}
  }
  await assert.rejects(jobs.decide(archive,'archive',send,assert.fail,()=>'original'))
  await jobs.decide(archive,'archive',send,assert.fail,assert.fail)
  assert.deepEqual(calls[0],calls[1])
  assert.deepEqual(calls[0],['archive',{job:'abc',key:'original',revision:0,archived:true}])
  const restored={...archive,revision:1,archived:true}
  await jobs.refresh(async()=>page(user,[restored]),op)
  await jobs.decide(restored,'archive',send,assert.fail,()=>'new')
  assert.equal(calls.at(-1)[1].archived,false)
  await jobs.refresh(async()=>page(user),op)
  await jobs.decide(restored,'archive',assert.fail,assert.fail,assert.fail)
})

import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import test from 'node:test'
import ts from 'typescript'

const source=readFileSync(new URL('../src/selection-tree.ts',import.meta.url),'utf8')
const compiled=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ES2022,target:ts.ScriptTarget.ES2022}}).outputText
const {FolderBrowser,PageError,key,ready,dirty,choose,selectionRequest,selectionIndex,profileList,readProfile,apiError}
  =await import('data:text/javascript;base64,'+Buffer.from(compiled).toString('base64'))
const items=(count,offset=0)=>Array.from({length:count},(_,i)=>({id:String(i+offset),name:'Map '+(i+offset),kind:'folder'}))

test('a saved profile restores unloaded exceptions and sends only the approved reference and policy',()=>{
  const {entries,drive}=JSON.parse(readFileSync(new URL('./selection-cases.json',import.meta.url),'utf8'))
  const entry=id=>({id,drive,...entries[id]})
  const rules=['projects','archive','keep'].map(id=>({...entry(id),include:id!=='archive'}))
  const selection={rules,profile:{name:'Projects',id:'profile',revision:4,edit:'private',eligible:['current'],rules}}
  assert.equal(selectionIndex(selection.rules).state(entry('projects')),'mixed')
  assert.equal(selectionIndex(selection.rules).state(entry('omit')),'unchecked')
  assert.equal(selectionIndex(selection.rules).state(entry('keep')),'checked')
  assert.equal(ready(selection,'changes','current'),true)
  assert.equal(ready(selection,'changes','history'),false)
  assert.throws(()=>selectionRequest(selection,'changes','history'))
  assert.deepEqual(selectionRequest(selection,'changes','current'),{scope:{format:1,rules,profile:{id:'profile',revision:4,mode:'current'}}})
  assert.deepEqual(selectionRequest(selection,'history','current'),{scope:{format:1,rules,profile:{id:'profile',revision:4}}})
  const changed={...selection,rules:choose(rules,entry('archive'),true)}
  assert.equal(dirty(changed),true)
  assert.equal(ready(changed,'changes','current'),false)
  assert.equal(ready(changed,'current','current'),false)
  assert.equal(ready({rules},'changes','current'),false)
  assert.deepEqual(selectionRequest({rules},'library','current'),{scope:{format:1,rules}})
  assert.deepEqual(selectionRequest(null,'changes','current'),{})
})

test('foreign, partial or malformed profile responses cannot replace the active selection',()=>{
  const rule={drive:'src',id:'file',kind:'file',path:['Read  me.md'],ancestors:['root'],include:true}
  const saved={name:'Documents',id:'profile',revision:4,edit:'private',eligible:['current'],rules:[rule]}
  assert.equal(readProfile(saved,'src','profile'),saved)
  assert.throws(()=>readProfile(saved,'dst','profile'))
  assert.throws(()=>readProfile(saved,'src','different'))
  for(const partial of [{rules:[]},{eligible:undefined},{eligible:['unknown']},{revision:null},{edit:''},
      {rules:[rule,rule]},{rules:[{...rule,path:['../file']}]},{rules:[{...rule,ancestors:[]}]}])
    assert.throws(()=>readProfile({...saved,...partial},'src','profile'))
  assert.deepEqual(profileList({profiles:[]}),[])
  assert.throws(()=>profileList({}))
  assert.throws(()=>profileList({profiles:[null]}))
  assert.equal(apiError(new Error('offline')),undefined)
  const denied=Object.assign(new Error('denied'),{status:403,operation:'sign-in',signInSide:'source'})
  assert.equal(apiError(denied),denied)
})

test('opening a branch requests one page and only load more requests the next',async()=>{
  const reads=[]
  const browser=new FolderBrowser('src',async(parent,page)=>{
    reads.push([parent,page])
    return parent===null ? {parent:'root',items:items(1)} :
      {parent,items:items(2,page ? 3 : 1),page:page ? undefined : 'next'}
  })
  assert.equal(reads.length,0)
  await browser.load(browser.root)
  const folder=browser.folders.get('root').rows[0]
  assert.deepEqual(reads,[[null,undefined]])
  await browser.load(folder)
  assert.deepEqual(reads.at(-1),['0',undefined])
  assert.equal(reads.length,2)
  assert.deepEqual(browser.folders.get(key(folder)).rows[0].ancestors,['root','0'])
  await browser.load(folder)
  assert.equal(reads.length,3)
  assert.deepEqual(reads.at(-1),['0','next'])
  assert.equal(browser.folders.get(key(folder)).rows.length,4)
  browser.close(folder)
  assert.equal(browser.folders.size,1)
  await browser.load(folder)
  assert.deepEqual(reads.at(-1),['0',undefined])
})

test('empty, temporary error, throttling and expired cursors have independent retry behavior',async()=>{
  const replies=[{items:items(2)}, {items:[]}, {items:items(1,2),page:'next'},
    new PageError('busy',60),new PageError('expired',0,true),{items:items(1,3)}]
  const pages=[]
  const browser=new FolderBrowser('drive',async(parent,page)=>{
    pages.push(page)
    const reply=replies.shift()
    if(reply instanceof Error)throw reply
    return {parent:parent || 'root',...reply}
  })
  await browser.load(browser.root)
  const [a,b]=browser.folders.get('root').rows
  await browser.load(a)
  await browser.load(b)
  await browser.load(b)
  const failed=browser.folders.get(key(b))
  assert.equal(failed.error,'busy')
  assert.equal(failed.rows.length,1)
  assert.equal(browser.folders.get(key(a)).rows.length,0)
  assert.equal(browser.folders.get(key(a)).error,undefined)
  await browser.load(b)
  assert.equal(pages.length,4)
  failed.retryAt=0
  await browser.load(b)
  assert.equal(browser.folders.get(key(b)).expired,true)
  assert.equal(pages.at(-1),'next')
  await browser.load(b)
  assert.equal(pages.at(-1),undefined)
  assert.equal(browser.folders.get(key(b)).rows[0].id,'3')
})

test('late responses after collapse or changing the account, site or drive never reappear',async()=>{
  const pending=[]
  const browser=new FolderBrowser('src',(parent,page,signal)=>new Promise(resolve=>pending.push({resolve,signal})))
  const first=browser.load(browser.root)
  const duplicate=browser.load(browser.root)
  assert.equal(pending.length,1)
  browser.close(browser.root)
  const second=browser.load(browser.root)
  pending[1].resolve({parent:'new',items:[]})
  pending[0].resolve({parent:'old',items:items(3)})
  await Promise.all([first,second,duplicate])
  assert.equal(browser.root.id,'new')
  assert.equal(browser.folders.get('root').rows.length,0)
  assert.equal(pending[0].signal.aborted,true)
  const last=browser.load(browser.root,true)
  browser.clear()
  pending[2].resolve({parent:'new',items:items(4)})
  await last
  assert.equal(browser.folders.size,0)
  assert.equal(browser.root.id,'')
  assert.equal(pending[2].signal.aborted,true)
})

test('malformed first pages and a moved item under an open sibling cannot construct a cyclic tree',async()=>{
  const replies=[{parent:'root',items:[{...items(1)[0],name:'../out'}]},
    {parent:'root',items:items(2)}, {parent:'0',items:items(1,2)}, {parent:'1',items:items(1,2)}]
  const browser=new FolderBrowser('src',async()=>replies.shift())
  await browser.load(browser.root)
  assert.equal(browser.root.id,'')
  assert.equal(browser.folders.get('root').expired,true)
  await browser.load(browser.root)
  const [a,b]=browser.folders.get('root').rows
  await browser.load(a)
  await browser.load(b)
  assert.equal(browser.folders.get(key(a)).rows.length,1)
  assert.equal(browser.folders.get(key(b)).expired,true)
  assert.deepEqual(browser.folders.get(key(b)).rows,[])
})

test('collapsing a throttled branch preserves its retry delay',async()=>{
  let requests=0
  const browser=new FolderBrowser('src',async parent=>{
    ++requests
    if (parent) throw new PageError('busy',60)
    return {parent:'root',items:items(1)}
  })
  await browser.load(browser.root)
  const folder=browser.folders.get('root').rows[0]
  await browser.load(folder)
  browser.close(folder)
  await browser.load(folder)
  assert.equal(requests,2)
  assert.ok(browser.folders.get(key(folder)).retryAt>Date.now())
})

test('wide multi-page trees evict stale rows and prior open branches',async()=>{
  let offset=0
  const browser=new FolderBrowser('drive',async parent=>{
    const result={parent:parent || 'root',items:items(100,offset),page:'next-'+offset}
    offset+=100
    return result
  })
  for(let i=0;i<5;i++)await browser.load(browser.root)
  const root=browser.folders.get('root')
  assert.equal(root.rows.length,300)
  assert.equal(root.rows[0].id,'200')
  assert.equal(root.cropped,true)
  for(const entry of root.rows.slice(0,20))await browser.load(entry)
  assert.ok([...browser.folders.values()].reduce((sum,folder)=>sum+folder.rows.length,0)<=1200)
  assert.equal(browser.folders.get('root').rows.length,300)
  assert.equal(browser.folders.has(key(root.rows[0])),false)
  assert.ok(browser.folders.has(key(root.rows[19])))
  browser.clear()
  assert.equal(browser.folders.size,0)
})

test('cropping a deep open chain aborts old continuations and prevents detached requests',async()=>{
  let late, offset=0
  const browser=new FolderBrowser('src',async(parent,page,signal)=>{
    if(page)return new Promise(resolve=>{late={signal,resolve}})
    const result={parent:parent || 'root',items:items(100,offset),page:'more'}
    offset+=100
    return result
  })
  await browser.load(browser.root)
  const [first,sibling]=browser.folders.get('root').rows
  const pending=browser.load(browser.root)
  let entry=first
  for (let i=0;i<12;i++){
    await browser.load(entry)
    entry=browser.folders.get(key(entry)).rows[0]
  }
  assert.equal(late.signal.aborted,true)
  late.resolve({parent:'root',items:items(100,5000)})
  await pending
  assert.deepEqual(browser.folders.get('root').rows,[first])
  assert.equal(browser.folders.get('root').cropped,true)
  await browser.load(sibling)
  assert.equal(browser.folders.has(key(sibling)),false)
  assert.equal(offset,1300)
})

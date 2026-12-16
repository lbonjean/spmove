import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import test from 'node:test'
import ts from 'typescript'

const source=readFileSync(new URL('../src/destination.ts',import.meta.url),'utf8')
const compiled=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ES2022,target:ts.ScriptTarget.ES2022}}).outputText
const {descend,readFolders,createdLibrary,createdFolder,targetFields}
  =await import('data:text/javascript;base64,'+Buffer.from(compiled).toString('base64'))

test('root preserves the old request and a chosen folder contains only the stable ID and display path',()=>{
  assert.deepEqual(targetFields(undefined),{})
  const trail=descend([],{id:'one',name:'A #100%'})
  const next=descend(trail,{id:'two',name:'B & C'})
  assert.deepEqual(trail,[{id:'one',path:'A #100%'}])
  assert.deepEqual(targetFields({...next.at(-1),url:'private'}),{target:{id:'two',path:'A #100%/B & C'}})
  for(const name of ['','..','/', 'a/b','a\\b','x\ny'])assert.throws(()=>descend(trail,{id:'two',name}))
  assert.throws(()=>descend(trail,{id:'one',name:'B'}))
})
test('folder navigation accepts filtered pages, and rejects a different parent or repeated cursor',()=>{
  const cursor='a'.repeat(64)
  const trail=[{id:'parent',path:'Projects'}]
  const first=readFolders({parent:'parent',items:[],page:cursor},trail)
  const child={id:'folder',kind:'folder',name:'Nest'}
  const page=readFolders({parent:'parent',items:[child]},trail,first)
  assert.deepEqual(page.items,[child])
  assert.equal(page.page,undefined)
  for(const value of [
    {items:[]},{parent:'foreign',items:[]},{parent:'parent',items:[],page:cursor},
    {parent:'parent',items:[],page:'https://example.test'},
    ...[{...child,kind:'file'},{...child,name:'../test'},{...child,id:'parent'},{...child,id:'..'}].map(row=>({parent:'parent',items:[row]}))
  ])assert.throws(()=>readFolders(value,trail,first))
  assert.throws(()=>readFolders({parent:'parent',items:[child]},trail,page))
  assert.throws(()=>readFolders({parent:'new',items:[]},[],first))
})
test('only an explicitly confirmed created object becomes the new location',()=>{
  const library={id:'b!test',name:'Test'}
  assert.deepEqual(createdLibrary({library:{...library,webUrl:'private'}},'Test',[]),library)
  assert.throws(()=>createdLibrary({library},'Test',[library]))
  assert.throws(()=>createdLibrary({library},'Other',[]))
  const trail=[{id:'one',path:'Parent'}]
  const target={id:'two',path:'Parent/Child'}
  assert.deepEqual(createdFolder({target},'Child',trail),[...trail,target])
  for(const malformed of [null,{target:{}},{target:{id:'one',path:target.path}},{target:{id:'two',path:'Child'}}])
    assert.throws(()=>createdFolder(malformed,'Child',trail))
})

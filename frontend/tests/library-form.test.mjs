import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import ts from 'typescript';

const source = readFileSync(new URL('../src/library-form.ts',import.meta.url),'utf8');
const compiled = ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ES2022}}).outputText;
const {downloadDetail,failureDetail,libraryOptions,volume,libraryProgress,transferLimits,publicationMeter} = await import('data:text/javascript;base64,'+Buffer.from(compiled).toString('base64'));

test('publication rates use elapsed time and include only published documents and decimal bytes',()=>{
  const measure=publicationMeter()
  const job={phase:'preparing',created:'10',updated:'2',writtenbytes:'500'}
  assert.match(measure(job,1000),/één minuut/)
  const next={...job,created:'22',updated:'3',failed:'90',skipped:'10',writtenbytes:'25000500'}
  assert.equal(measure(next,61000),'13 documenten/min · 1,5 GB/u · gemiddelde over 60 s')
  for(let i=2;i<=5;i++) measure(next,i*60000+1000)
  assert.equal(measure(next,361000),'0 documenten/min · 0 GB/u · gemiddelde over 300 s')
  assert.match(measure({...next,writtenbytes:'25000501'},376000),/< 0,01 GB/)
  assert.match(measure(job,391000),/één minuut/)
  assert.match(measure(next,600000),/één minuut/)
  assert.equal(measure({...next,phase:'completed'},660000),'')
  assert.equal(measure({...next,created:null},670000),'')
})

test('whole-library defaults, a positive cap and current-only mode produce explicit preview options', () => {
  assert.deepEqual(libraryOptions('history',''),{mode:'history',limit:null});
  assert.deepEqual(libraryOptions('current','10'),{mode:'current',limit:10});
  for (const limit of ['0','-1','1.5','invalid',Number.MAX_SAFE_INTEGER+1]) assert.throws(()=>libraryOptions('history',limit));
  assert.throws(()=>libraryOptions('unexpected',null));
});

test('selected and written bytes are displayed as decimal MB or GB without counting skips', () => {
  assert.equal(volume('0'),'0.00 MB');
  assert.equal(volume('1250000'),'1.25 MB');
  assert.equal(volume('1250000000'),'1.25 GB');
});

test('tree scan never uses the document limit as a percentage denominator', () => {
  const view=libraryProgress({phase:'inventorying',stage:'tree',scanned:'305',scannedfolders:'96',limit:'10'})
  assert.equal(view.percent,null)
  assert.match(view.detail,/305 documenten gevonden · 96 mappen/)
  assert.equal(libraryProgress({phase:'inventorying',stage:'versions',selected:'10',scanned:'5'}).percent,50)
  assert.equal(libraryProgress({phase:'preview',selected:'0'}).percent,100)
})

test('copy progress counts terminal outcomes, not attempts or written bytes', () => {
  const job={phase:'preparing',selected:'10',created:'2',updated:'1',skipped:'2',conflicted:'1',failed:'1'}
  assert.equal(libraryProgress(job).percent,70)
  assert.equal(libraryProgress({...job,phase:'completed',created:'5'}).percent,100)
  assert.equal(libraryProgress({phase:'requested',selected:'10',scanned:'10'}).percent,0)
  assert.equal(libraryProgress({phase:'preparing',selected:'0'}).percent,null)
  for(const phase of ['failed','indeterminate']) assert.equal(libraryProgress({phase}),null)
})

test('folder phases use their own denominator', () => {
  for (const phase of ['inventorying','preparing']) {
    const view=libraryProgress({phase,stage:'folders',scannedfolders:'2',foldercount:'8',selected:'500'})
    assert.equal(view.percent,25)
    assert.equal(view.detail,'2 van 8 mappen')
  }
})

test('item hints include folders and stale hints disappear', () => {
  const job={phase:'inventorying',stage:'tree',scanned:'20',scannedfolders:'5',limit:'10'}
  assert.equal(libraryProgress({...job,itemhint:'100'}).percent,25)
  assert.equal(libraryProgress({...job,itemhint:'25'}).percent,99)
  assert.equal(libraryProgress({...job,itemhint:'19'}).percent,null)
  assert.equal(libraryProgress({...job,itemhint:'0'}).percent,null)
})

test('direct synchronization reports completed outcomes without a fabricated total', () => {
  const running=libraryProgress({phase:'preparing',stage:'sync',created:'2',updated:'3',skipped:'4',conflicted:'1'})
  assert.equal(running.percent,null)
  assert.equal(running.detail,'10 documenten verwerkt')
  assert.equal(libraryProgress({phase:'completed',stage:'sync'}).percent,100)
})

test('notebook components are a subset of failures and missing counts stay hidden', () => {
  assert.equal(failureDetail({failed:'34',notebookfailed:'32'}),'Mislukte bestanden · OneNote-onderdelen 32 · Overige 2')
  for (const notebookfailed of [undefined,null,'','0','35','invalid']) {
    assert.equal(failureDetail({failed:'34',notebookfailed}),'')
  }
})

test('queue distinguishes zero, unavailable and staged work for this job', () => {
  const job = {phase:'preparing',downloadsample:'1800000000',downloadfiles:'5',downloadready:'12',downloadempty:'120'}
  assert.match(downloadDetail(job),/meting niet beschikbaar/)
  assert.match(downloadDetail({...job,downloaddepth:'0'}),/circa 0 berichten .*sinds 2 min .*in downloadfase 5 documenten .*import 12 documenten/)
  assert.doesNotMatch(downloadDetail({...job,downloaddepth:'1'}),/leeg/)
  assert.match(downloadDetail({...job,importlimit:'3',importactive:'2',importwaiting:'8'}),/in behandeling 2\/3 · wachtend 8/)
  assert.equal(downloadDetail({...job,phase:'completed'}),'')
  assert.equal(downloadDetail({phase:'preparing'}),'')
})

test('transfer settings have separate integer ceilings and no extra fields',()=>{
  assert.deepEqual(transferLimits({download:8,upload:10,revision:'old'}),{download:8,upload:10})
  assert.deepEqual(transferLimits({download:1,upload:1}),{download:1,upload:1})
  for(const [download,upload] of [[9,1],[1,11],[1.5,2],[true,1],[0,2],[2,-1],['',2]])
    assert.throws(()=>transferLimits({download,upload}))
})

test('sampling must be explicitly opted in',()=>{
  assert.deepEqual(transferLimits({download:4,upload:10,sampling:true}),{download:4,upload:10,sampling:true})
  assert.deepEqual(transferLimits({download:4,upload:10,sampling:'false'}),{download:4,upload:10})
})

test('active package progress keeps verification and publication distinct from job totals', () => {
  const job={phase:'preparing',stage:'sync',created:'73',failed:'2',verification:{checked:90,total:100,finished:20}}
  assert.deepEqual(libraryProgress(job),{heading:'Controle van actieve pakketten',detail:'90 van 100 documenten · hele opdracht 75 verwerkt',percent:90,active:true})
  const publishing=libraryProgress({...job,verification:{checked:100,total:100,finished:32}})
  assert.equal(publishing.heading,'Afhandeling van actieve pakketten')
  assert.equal(publishing.percent,32)
  assert.equal(libraryProgress({...job,phase:'completed'}).percent,100)
  assert.equal(libraryProgress({...job,verification:null}).percent,null)
})

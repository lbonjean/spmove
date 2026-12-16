import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import ts from 'typescript';

const selectionSource=readFileSync(new URL('../src/selection-tree.ts',import.meta.url),'utf8')
const selectionModule=ts.transpileModule(selectionSource,{compilerOptions:{module:ts.ModuleKind.ES2022,target:ts.ScriptTarget.ES2022}}).outputText
const {choose,selectionIndex}=await import('data:text/javascript;base64,'+Buffer.from(selectionModule).toString('base64'))
const cases=JSON.parse(readFileSync(new URL('./selection-cases.json',import.meta.url),'utf8'))
const entry=id=>({drive:cases.drive,id,...cases.entries[id]})
for(const example of cases.cases){
  test(example.name,()=>{
    const rules=example.steps.reduce((old,[id,include])=>choose(old,entry(id),include),[])
    assert.deepEqual(rules,example.rules.map(([id,include])=>({...entry(id),include})))
    for(const id of Object.keys(cases.entries)){
      const expected=example.mixed.includes(id)?'mixed':example.included.includes(id)?'checked':'unchecked'
      assert.equal(selectionIndex(rules).state(entry(id)),expected,id)
    }
  })
}

const source = readFileSync(new URL('../src/library-form.ts',import.meta.url),'utf8');
const compiled = ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ES2022}}).outputText;
const {downloadDetail,failureDetail,reportedCauses,libraryOptions,volume,libraryProgress,transferLimits,publicationRate,transferRows} = await import('data:text/javascript;base64,'+Buffer.from(compiled).toString('base64'));

test('stage totals show the full volume of each package and keep queue warnings',()=>{
  const stages=Object.fromEntries(['download','package','prepared','import','status','verify'].map(
    (key,i)=>[key,{packages:1,files:i+1,bytes:[50,1400,0,500000,3220000000,33180000][i]}]))
  const job={phase:'preparing',transfer:{stages},downloadsample:'300',flowpause:'source'}
  const rows=transferRows(job)
  assert.deepEqual(rows.map(r=>r.size),['50 B','1,4 kB','0 B','500 kB','3,22 GB','33,18 MB'])
  assert.equal(rows[2].key,'prepared')
  assert.equal(rows[4].title,'SharePoint')
  assert.equal(rows[4].files,'5')
  assert.equal(rows[5].packages,1)
  assert.match(downloadDetail(job),/Downloadwachtrij.*Bronquotum laag/)
  assert.doesNotMatch(downloadDetail(job),/in downloadfase/)
  for(const changed of [{phase:'completed'},{downloadsample:''},{transfer:{stages:{}}}]){
    assert.deepEqual(transferRows({...job,...changed}),[])
  }
  for(const changed of [{packages:0},{packages:12,files:12},{files:250},{files:0},{bytes:-1},{bytes:'private'}]){
    const bad={...job,transfer:{stages:{...stages,download:{...stages.download,...changed}}}}
    assert.deepEqual(transferRows(bad),[])
    assert.match(downloadDetail(bad),/in downloadfase/)
  }
})

test('publication rates survive reloads and distinguish full hour from job average',()=>{
  const job={jobrate:{documents:13,gb:1.5}}
  assert.match(publicationRate(job),/nog geen volledig meetuur/)
  assert.equal(publicationRate({...job,hourrate:{documents:0,gb:0}}),'Afgelopen uur · 0 GB/u · 0 documenten/min\nHele opdracht · 1,5 GB/u · 13 documenten/min')
  assert.match(publicationRate({jobrate:{documents:1,gb:0.001}}),/< 0,01 GB/)
  assert.equal(publicationRate({}),'')
  assert.match(publicationRate({...job,servicehour:{confirmed:3599,longestGap:1}}),/99,9%.*activiteit 1 s/)
  assert.match(publicationRate({...job,servicehour:{confirmed:3600,longestGap:0}}),/100%$/)
  assert.doesNotMatch(publicationRate(job),/bevestigde import/)
})
test('metadata mode excludes random hashing',()=>{
  assert.deepEqual(transferLimits({download:1,upload:4,trustImport:true,sampling:true}),{download:1,upload:4,trustImport:true})
})

test('only allowlisted job causes appear, separately from prior package errors',()=>{
  const causes=['DestinationFolderConflict','DestinationFolderConflict','private','__proto__','HTTP404?secret']
  const job={conflicted:'4',failed:'0',reportedcauses:causes}
  assert.deepEqual(reportedCauses(job),['De doelmap is geblokkeerd of het pad is al in gebruik.'])
  assert.deepEqual(reportedCauses({...job,conflicted:'0'}),[])
  assert.deepEqual(reportedCauses({failed:'2',reportedcauses:['RevisionChanged','HTTP423']}),
    ['Een bronversie is gewijzigd tijdens de overdracht.','Onderdeel vergrendeld (HTTP 423).'])
  for (const bad of [null,undefined,'HTTP403',{},[null,'private message']]) {
    assert.deepEqual(reportedCauses({...job,reportedcauses:bad}),[])
  }
})

test('package errors explain a portion of the reported failures without adding to them',()=>{
  const job={failed:'375',packageissue:{stage:'download',reason:'HTTP403',count:249}}
  assert.equal(failureDetail(job),'Geregistreerde pakketfout bij download · 249 van de 375 mislukkingen · HTTP403')
  assert.match(failureDetail({...job,notebookfailed:'58'}),/Overige 317.*Geregistreerde pakketfout bij download/)
  assert.equal(failureDetail({...job,failed:'0'}),'')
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

test('selected jobs ignore whole-library hints until a selected total is available',()=>{
  const selected={scopeformat:'1',phase:'inventorying',stage:'tree',itemhint:'500',scanned:'10'}
  const inventory=libraryProgress(selected)
  assert.equal(inventory.percent,null)
  assert.equal(inventory.detail,'10 documenten gevonden')
  assert.equal(libraryProgress({...selected,scopeformat:undefined}).percent,2)
  const direct={...selected,phase:'preparing',stage:'sync',created:'8',updated:'2',deleted:'35'}
  assert.equal(libraryProgress({...direct,copyflow:'folders'}).heading,'Kopie in uitvoering')
  assert.deepEqual(libraryProgress(direct),{heading:'Selectie synchroniseren',detail:'10 documenten verwerkt',percent:null,active:true})
  assert.equal(libraryProgress({...direct,verification:{checked:2,total:5,finished:0}}).percent,null)
  assert.equal(libraryProgress({...direct,phase:'completed'}).percent,100)
  assert.equal(libraryProgress({...selected,stage:'versions',selected:'20'}).percent,50)
  assert.equal(libraryProgress({...selected,phase:'requested'}).detail,'0 documenten verwerkt')
})

test('copy progress counts terminal outcomes, not attempts or written bytes', () => {
  const job={phase:'preparing',selected:'10',created:'2',updated:'1',skipped:'2',conflicted:'1',failed:'1'}
  assert.equal(libraryProgress(job).percent,70)
  assert.equal(libraryProgress({...job,phase:'completed',created:'5'}).percent,100)
  assert.equal(libraryProgress({phase:'requested',selected:'10',scanned:'10'}).percent,0)
  assert.equal(libraryProgress({phase:'preparing',selected:'0'}).percent,null)
  for(const selected of [undefined,'0','100']){
    assert.equal(libraryProgress({phase:'preparing',created:'250',selected}).detail,'250 documenten verwerkt')
  }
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
  assert.match(downloadDetail({...job,packaging:2,flowpause:'source'}),/in opbouw 2 .*Bronquotum laag/)
  assert.match(downloadDetail({...job,flowpause:'shared'}),/Gedeelde wachttijd/)
  assert.match(downloadDetail({...job,flowpause:'destination'}),/Doelquotum laag.*publicaties wachten/)
  const idle={...job,importactive:'0',importwaiting:'3',importidle:208}
  assert.match(downloadDetail(idle),/Sinds 3 min .*geen actieve import gemeld/)
  for(const change of [{importidle:59},{importwaiting:'0'},{importactive:'1'},{submitted:1},{uploading:1}]){
    assert.doesNotMatch(downloadDetail({...idle,...change}),/geen actieve import gemeld/)
  }
  const importwait={seconds:391,event:'JobWarning'}
  assert.match(downloadDetail({...job,submitted:1,importwait}),/wacht 6 min op de eindstatus.*waarschuwing/)
  assert.doesNotMatch(downloadDetail({...job,submitted:0,importwait}),/eindstatus/)
  assert.doesNotMatch(downloadDetail({...job,submitted:1,importwait:{...importwait,seconds:119}}),/eindstatus/)
  const slow={...job,submitted:5,importwait:{...importwait,seconds:900,delayed:3}}
  assert.match(downloadDetail(slow),/Van de 5 ingediende pakketten wachten er 3 al minstens 15 minuten/)
  for(const changed of [{delayed:6},{delayed:1},{delayed:2.5},{seconds:899}]){
    assert.doesNotMatch(downloadDetail({...slow,importwait:{...slow.importwait,...changed}}),/al minstens/)
  }
})

test('oldest service event includes its age and only a bounded provisional file count',()=>{
  const job={phase:'preparing',downloadsample:'1800000000',submitted:1}
  const sample={seconds:2000,event:'JobProgress',sinceEvent:1450,reportedFiles:72,packageFiles:249}
  const detail=extra=>downloadDetail({...job,importwait:{...sample,...extra}})
  assert.match(detail({}),/wacht 33 min.*72 van 249 bestanden volgens SharePoint.*ontvangen 24 min geleden/)
  assert.match(detail({reportedFiles:0,sinceEvent:20}),/0 van 249.*minder dan 1 min/)
  assert.match(detail({event:'JobPostponed'}),/uitgesteld · ontvangen 24 min/)
  for(const extra of [{sinceEvent:2001},{sinceEvent:-1},{sinceEvent:2.5},{sinceEvent:undefined}]){
    assert.doesNotMatch(detail(extra),/ontvangen|van 249/)
  }
  for(const extra of [{event:'JobPostponed'},{event:'JobQueued'},{reportedFiles:250},{reportedFiles:'10'},
                       {packageFiles:250},{packageFiles:0},{packageFiles:0.5}]){
    assert.doesNotMatch(detail(extra),/bestanden volgens/)
  }
  assert.doesNotMatch(downloadDetail({...job,submitted:0,importwait:sample}),/eindstatus|ontvangen|van 249/)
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

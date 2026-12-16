// Optional full-build test. No Azure service or existing browser profile is used.
const {chromium}=require('playwright')
const assert=require('node:assert/strict')
const path=require('node:path')
const {spawn}=require('node:child_process')
const {createInterface}=require('node:readline')
const {once}=require('node:events')

const root=path.resolve(__dirname,'../../..')
const api=path.join(root,'api-ui')
const server=spawn(process.env.PYTHON || 'python3',['-u',path.join(api,'tests','overview_browser.py')],{
  stdio:['pipe','pipe','inherit'],
  env:{...process.env,PYTHONPATH:[api,process.env.PYTHONPATH].filter(Boolean).join(path.delimiter)}
})
const closed=once(server,'close')
const clients=[]
createInterface({input:server.stdout}).on('line',line=>clients.shift().resolve(JSON.parse(line)))
server.on('close',()=>{
  for(const client of clients.splice(0))client.reject(Error('Fixture process closed'))
})
const call=obj=>new Promise((resolve,reject)=>{
  if(server.exitCode!==null)return reject(Error('Fixture unavailable'))
  clients.push({resolve,reject})
  server.stdin.write(JSON.stringify(obj)+'\n')
})
const get=(p,name)=>p.getByRole('button',{name,exact:true})
async function run(){
 const browser=await chromium.launch({channel:'chromium',headless:true,chromiumSandbox:true})
 try{
 const errors=[]
 const actions=[]
 async function open(who,width){
  const p=await browser.newPage({viewport:{width,height:960}})
  p.setDefaultTimeout(7500)
  p.on("pageerror",err=>errors.push(err.name+' '+err.message.slice(0,100)))
  const user={name:who}
  p.currentUser=user
  await p.route("**/*",async r=>{
    const u=new URL(r.request().url()), route=u.pathname
    if(u.host!=='spmove.invalid')return r.abort()
    if(route==='/'||/^\/assets\/[\w.-]+$/.test(route))return r.fulfill({path:root+'/frontend/dist'+(route==='/'?'/index.html':route)})
    if(route.startsWith("/api/operator/")){
      const obj={action:route.slice(14),user:user.name,query:Object.fromEntries(u.searchParams.entries())}
      if(r.request().method()==='POST'){obj.data=r.request().postDataJSON();obj.viewer=r.request().headers()['x-spmove-viewer'];actions.push(obj.action)}
      const [status,data]=await call(obj)
      return r.fulfill({status,json:data})
    }
    return r.abort()
  })
  await p.goto("https://spmove.invalid")
  return p
 }
 const admin=await open('admin',1192), owner=await open('owner',375)
 await get(owner,'Stoppen').first().waitFor()
 await get(admin,'Alle opdrachten').click()
 const filter=admin.getByRole('combobox',{name:'Bronbibliotheek'})
 await filter.waitFor()
 await admin.getByText('250 documenten verwerkt',{exact:true}).waitFor()
 await admin.locator('article').nth(2).waitFor()
 assert.equal(await get(owner,'Alle opdrachten').count(),0)
 assert.equal(await owner.locator('article').count(),2)
 assert.equal(await admin.getByText('individueel-prive.docx').count(),1)
 assert.equal(await get(admin,'Pauzeren').count(),0)
 for(const ui of [owner,admin]){
   const log=ui.getByRole('tab',{name:'Bestandslogboek'})
   await log.click()
   await ui.getByText('Gekopieerd met afwijking').waitFor()
   await ui.getByText('Notities Project/Sectie.one').waitFor()
   await ui.getByText('Doel · 170 B').waitFor()
   assert.equal(await ui.getByRole('row').count(),4)
   assert.ok(await ui.evaluate(()=>document.documentElement.clientWidth>=document.documentElement.scrollWidth))
   await log.press('Home')
   await ui.getByRole('tab',{name:'Overzicht',selected:true}).waitFor()
   assert.equal(await ui.getByRole('row').count(),0)
 }
 assert.deepEqual(actions,['file-log','file-log'])
 await get(owner,'Pauzeren').click()
 await owner.getByText('Wordt gepauzeerd',{exact:true}).waitFor()
 const [,paused]=await call({action:'settle'})
 assert.equal(paused.phase,'paused')
 await get(owner,'Vernieuwen').click()
 await owner.getByText('Gepauzeerd',{exact:true}).waitFor()
 await get(owner,'Hervatten').click()
 await get(owner,'Pauzeren').waitFor()
 assert.deepEqual(actions.slice(2),['pause','resume'])
 actions.length=0
 await get(admin,'Vernieuwen').click()
 await get(admin,'Vernieuwen').waitFor()
 await filter.selectOption({label:'Berichten'})
 await get(admin,'Stoppen').waitFor()
 assert.equal(await admin.locator('article').count(),1)
 admin.once('dialog',d=>d.dismiss())
 await get(admin,'Stoppen').click()
 assert.deepEqual(actions,[])
 admin.once('dialog',d=>{assert.match(d.message(),/Ingediend door/);assert.match(d.message(),/SharePoint/);return d.accept()})
 await get(admin,'Stoppen').click()
 await admin.locator('article').getByText('Wordt gestopt',{exact:true}).waitFor()
 await get(owner,'Vernieuwen').click()
 await owner.getByText('Wordt gestopt',{exact:true}).waitFor()
 assert.deepEqual(actions,['stop'])
 const [,state]=await call({action:'settle'})
 assert.equal(state.phase,'stopped')
 await get(admin,'Vernieuwen').click()
 await admin.locator('article').getByText('Gestopt',{exact:true}).waitFor()
 await get(admin,'Archiveren').click()
 await admin.getByText('Geen opdrachten voor deze weergave.').waitFor()
 await get(owner,'Vernieuwen').click()
 await owner.getByText('1 opdracht ·',{exact:false}).waitFor()
 const box=admin.getByRole('checkbox',{name:'Gearchiveerde opdrachten tonen'})
 await box.check()
 await get(admin,'Uit archief halen').waitFor()
 assert.equal(await filter.inputValue(),'Berichten')
 assert.equal(await owner.getByRole('checkbox',{name:'Gearchiveerde opdrachten tonen'}).isChecked(),false)
 await get(admin,'Uit archief halen').click()
 await get(admin,'Archiveren').waitFor()
 await get(owner,'Vernieuwen').click()
 await owner.getByText('Gestopt',{exact:true}).waitFor()
 assert.deepEqual(actions,['stop','archive','archive'])
 const log=owner.getByRole('tab',{name:'Bestandslogboek'})
 await log.click()
 await owner.getByText('Gekopieerd met afwijking').waitFor()
 await owner.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
 await call({action:'final-log-row'})
 await get(owner,'Vernieuwen').click()
 await owner.getByText(/Mislukt 3 ·/).waitFor({state:'attached'})
 await owner.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
 await owner.getByText('Laatste melding.docx').waitFor()
 assert.deepEqual(actions.slice(3),['file-log','file-log'])
 await log.press('Home')
 actions.length=0
 await call({action:'ended-review'})
 const review=ui=>ui.locator('article').filter({hasText:'Versieproef'})
 await get(owner,'Vernieuwen').click()
 await review(owner).getByText('Handmatige controle nodig',{exact:true}).waitFor()
 await get(admin,'Vernieuwen').click()
 await filter.selectOption({label:'Versieproef'})
 await get(review(admin),'Archiveren').waitFor()
 assert.deepEqual(actions,[])
 await get(review(owner),'Importtellers bekijken').press('Enter')
 await review(owner).getByText('SharePoint-import van dit pakket').waitFor()
 assert.deepEqual(await review(owner).locator('dd').allTextContents(),['8','36','0','1'])
 assert.ok(await owner.evaluate(()=>document.documentElement.clientWidth>=document.documentElement.scrollWidth))
 await get(owner,'Vernieuwen').click()
 await get(review(owner),'Archiveren').press('Enter')
 await review(owner).waitFor({state:'detached'})
 await get(admin,'Vernieuwen').click()
 await get(review(admin),'Uit archief halen').waitFor()
 await review(admin).getByText('Handmatige controle nodig',{exact:true}).waitFor()
 assert.equal(await get(review(admin),'Reservering vrijgeven').count(),0)
 const archivedReviews=owner.getByRole('checkbox',{name:'Gearchiveerde opdrachten tonen'})
 await archivedReviews.check()
 const release=get(review(owner),'Reservering vrijgeven')
 await release.waitFor()
 owner.once('dialog',d=>d.dismiss())
 await release.click()
 assert.deepEqual(actions,['import-receipt','archive'])
 let releaseText
 owner.once('dialog',d=>{releaseText=d.message();return d.accept()})
 await release.press('Enter')
 await review(owner).getByText(/Reservering vrijgegeven/).waitFor()
 assert.match(releaseText,/definitief/)
 assert.equal(await release.count(),0)
 assert.ok(await owner.evaluate(()=>document.documentElement.clientWidth>=document.documentElement.scrollWidth))
 await get(admin,'Vernieuwen').click()
 await review(admin).getByText(/Reservering vrijgegeven/).waitFor()
 await get(review(admin),'Uit archief halen').click()
 await get(review(admin),'Archiveren').waitFor()
 await get(owner,'Vernieuwen').click()
 await review(owner).getByText('Handmatige controle nodig',{exact:true}).waitFor()
 await review(owner).getByText(/Reservering vrijgegeven/).waitFor()
 await archivedReviews.uncheck()
 assert.deepEqual(actions,['import-receipt','archive','release','archive'])
 async function browse(){
   await get(owner,'Bibliotheken ophalen').click()
   await owner.locator('form').nth(1).getByRole('combobox').first().click()
   await owner.getByRole('option',{name:'Deelkopie'}).click()
   const folder=owner.getByRole('checkbox',{name:'Map Projects',exact:true})
   await folder.waitFor()
   await owner.getByText('Profielen verwerken…').waitFor({state:'hidden'})
   return folder
 }
 await (await browse()).check()
 await owner.getByLabel('Profielnaam').fill('Mijn proefselectie')
 await get(owner,'Selectie opslaan').click()
 await owner.getByText(/Actief profiel · Mijn proefselectie · revisie 1/).waitFor()
 await admin.setViewportSize({width:375,height:900})
 const width=async p=>p.evaluate(()=>[document.documentElement.clientWidth,document.documentElement.scrollWidth])
 for(const ui of [owner,admin]){
   const [w,content]=await width(ui)
   assert.ok(content<=w,'overflow '+w+' '+content)
 }
 owner.currentUser.name='second'
 await get(owner,'Vernieuwen').click()
 await owner.getByText('individueel-prive.docx',{exact:true}).waitFor()
 assert.equal(await owner.getByText(/Mijn proefselectie/).count(),0)
 assert.equal(await owner.getByRole('checkbox',{name:'Map Projects'}).count(),0)
 assert.equal(await (await browse()).isChecked(),false)
 assert.equal(await get(owner,'Profiel openen').count(),0)
 owner.currentUser.name='norole'
 await owner.getByRole('checkbox',{name:'Map Projects',exact:true}).check()
 await owner.getByLabel('Profielnaam').fill('Geen toegang')
 await get(owner,'Selectie opslaan').click()
 await owner.getByRole('link',{name:'Aanmelden met Microsoft'}).waitFor()
 assert.equal(await owner.locator('article').count(),0)
 assert.equal(await owner.getByLabel('Profielnaam').count(),0)
 assert.equal(actions.filter(a=>a==='save-profile').length,2)
 admin.currentUser.name='second'
 await get(admin,'Vernieuwen').click()
 await admin.getByText('individueel-prive.docx',{exact:true}).waitFor()
 assert.equal(await get(admin,'Alle opdrachten').count(),0)
 assert.equal(await admin.getByRole('checkbox',{name:'Gearchiveerde opdrachten tonen'}).isChecked(),false)
 admin.currentUser.name='norole'
 await get(admin,'Vernieuwen').click()
 await admin.getByRole('link',{name:'Aanmelden met Microsoft'}).waitFor()
 await admin.getByRole('link',{name:'Afmelden of account wisselen'}).waitFor()
 assert.equal(await admin.locator('article').count(),0)
 assert.deepEqual(errors,[])
 console.log('Verified personal and admin access, logs, pause, resume, stop, archive, selection profiles, account change, denial and 375px layout')
 }finally{await browser.close()}
}

async function verify(){
  try{
    await run()
  }finally{
    server.stdin.end()
    const [exit]=await closed
    assert.equal(exit,0)
  }
}
verify().catch(err=>{console.error(err.message);process.exitCode=1})

// Run against the production build. Fulfill every request locally.
const {chromium}=require('playwright')
const assert=require('node:assert/strict')
const path=require('node:path')
const dist=path.resolve(__dirname,'../../dist')
const source='https://source.example.test/sites/src'
const destination='https://target.example.test/sites/dst'
const viewer={id:'owner',label:'Operator',tenant:'tenant',instance:'test',administrator:true}
const library={id:'new',name:'Nieuwe documenten'}
const top={id:'a',path:'Ontwerpen #50%'}
const parent={id:'b',path:top.path+'/Archief'}
const target={id:'c',path:parent.path+'/Proef'}
const folder=(location)=>({kind:'folder',id:location.id,name:location.path.split('/').at(-1)})
const cursor='1'.repeat(64)

async function run(){
 const browser=await chromium.launch({channel:'chromium',headless:true,chromiumSandbox:true})
 try{
  const page=await browser.newPage({viewport:{width:375,height:900}})
  page.setDefaultTimeout(5000)
  const errors=[], commands=[]
  let lag=false, submitting, libraries=[], created=false, hold, stale=false, denied=false
  const actions=name=>commands.filter(cmd=>cmd.action===name).map(cmd=>cmd.data)
  const button=name=>page.getByRole('button',{name,exact:true})
  const click=name=>button(name).click()
  const input=name=>page.getByRole('textbox',{name,exact:true})
  const pick=async (select,name)=>{
    await select.click()
    await page.getByRole('option',{name,exact:true}).click()
  }
  const fits=async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth))
  page.on('pageerror',error=>errors.push(error.message))
  await page.route('**/*',async r=>{
    const req=r.request(),url=new URL(req.url()),route=url.pathname
    if(url.origin!=='https://spmove.invalid')return r.abort()
    if(route==='/' || /^\/assets\/[\w.-]+$/.test(route))
      return r.fulfill({path:path.join(dist,route==='/'?'index.html':route)})
    if(!route.startsWith('/api/operator/'))return r.abort()
    const action=route.slice('/api/operator/'.length)
    const respond=(json,status=200)=>r.fulfill({json,status})
    const include=actions('sync').length && !lag
    if(action==='jobs')lag=false
    if(action==='jobs'||action==='all-jobs')return respond({view:action,viewer,total:1,source,destination,
      selection:'profiles',filters:{},jobs:[{job:'job',kind:'library',phase:'completed',sourcename:'Documenten',
      destname:library.name,destpath:target.path,submitter:viewer.id,submitterLabel:viewer.label},
      ...(include?[{job:'synthetic',kind:'library',copyflow:actions('sync').at(-1).copyflow,phase:'preparing',sourcename:'Documenten',destname:library.name,submitter:viewer.id}]:[])]})
    if(req.method()!=='POST'||req.headers()['x-spmove-viewer']!==viewer.id)errors.push('identity on '+action)
    const data=req.postDataJSON()
    commands.push({action,data})
    if(data.source!==source || data.destination!==destination)errors.push('site pair on '+action)
    if(action==='libraries')return respond({source:[{id:'src',name:'Documenten'}],destination:libraries,grants:[]})
    if(action==='counts')return respond({itemhint:'10'})
    if(action==='children')return respond({parent:'src-root',items:[{kind:'folder',id:'projects',name:'Projecten'}]})
    if(action==='profiles')return respond({profiles:[{id:'old',name:'Oud profiel',revision:1}]})
    if(action==='profile')return respond({id:'old',name:'Oud profiel',revision:1,edit:'edit',eligible:['current'],
      rules:[{kind:'file',include:true,id:'file',drive:data.sourcedrive,path:['file.jpg'],ancestors:['src-root']}]})
    if(action==='save-profile')return respond({id:'profile',edit:'edit',name:data.name,rules:data.scope.rules,revision:1,eligible:[]})
    if(action==='sync'){
      if(submitting)await submitting
      lag=actions('sync').length===1
    }
    if(['preview','sync','submit'].includes(action))return respond({job:'synthetic'})
    if(action==='destination/library'){
      if(data.name!==library.name)return respond({message:'Aanmaak niet bevestigd. Vernieuw de lijst.'},409)
      libraries=[library,{id:'existing',name:'Bestaand'}]
      return respond({library},201)
    }
    if(action==='destination/folder'){
      if(data.target?.id!==parent.id || data.name!=='Proef')return respond({},400)
      if(actions('destination/folder').length===1)
        return respond({operation:'destination-reserved',message:'Doelbibliotheek gereserveerd. Kies Reservering vrijgeven.'},409)
      created=true
      return respond({target},201)
    }
    if(action==='destination/folders'){
      if(hold)await hold
      if(denied)return respond({message:'Meld je opnieuw aan.',signInSide:'destination',operation:'destination-folder'},403)
      if(!data.target)return respond(data.page===cursor?{parent:'root',items:[folder(top)]}:{parent:'root',items:[],page:cursor})
      if(stale)return respond({parent:'wrong',items:[]})
      const items=data.target.id===top.id?[folder(parent)]:data.target.id===parent.id&&created?[folder(target)]:[]
      return respond({parent:data.target.id,items})
    }
    errors.push(action)
    return respond({},400)
  })
  await page.goto('https://spmove.invalid/')
  await page.getByText('Doelmap · '+target.path).waitFor()
  await click('Bibliotheken ophalen')
  const inventory=button('Kopie starten')
  const type=page.locator('form').nth(1).getByRole('combobox').first()
  await type.click()
  assert.deepEqual(await page.getByRole('option').allTextContents(),['1-op-1-kopie','Deelkopie'])
  await page.keyboard.press('Escape')
  await click('Nieuwe bibliotheek')
  assert.ok(await inventory.isDisabled())
  const name=input('Naam nieuwe bibliotheek')
  await name.fill('Geen/pad')
  assert.ok(await button('Bibliotheek aanmaken').isDisabled())
  await name.press('Escape')
  await click('Nieuwe bibliotheek')
  await name.fill('Vertraagd')
  await name.press('Enter')
  await page.getByText(/Aanmaak niet bevestigd/).waitFor()
  assert.ok(await button('Bibliotheek aanmaken').isDisabled())
  await click('Annuleren')
  await click('Bibliotheken ophalen')
  await click('Nieuwe bibliotheek')
  await name.fill(library.name)
  await name.press('Enter')
  await page.getByText('Bibliotheek '+library.name+' aangemaakt en geselecteerd.').waitFor()
  assert.deepEqual(actions('destination/library'),['Vertraagd',library.name].map(name=>({source,destination,name})))
  assert.equal(actions('preview').length,0)
  await click('Bibliotheken ophalen')
  await pick(page.getByRole('combobox',{name:'Doelbibliotheek'}),library.name)
  assert.equal(await button('Map kiezen').count(),0)
  await pick(type,'Deelkopie')
  assert.ok(await inventory.isDisabled())
  await click('Map kiezen')
  await click('Meer mappen laden')
  await click('Open '+top.path)
  await click('Open Archief')
  await page.getByText('Geen submappen.').waitFor()
  await fits()
  await click('Nieuwe map')
  await input('Naam nieuwe map').fill('Proef')
  await click('Map aanmaken')
  await page.getByText(/Doelbibliotheek gereserveerd/).waitFor()
  assert.equal(await input('Naam nieuwe map').inputValue(),'Proef')
  assert.equal(await button('Map aanmaken').isEnabled(),true)
  assert.equal(actions('destination/folder').length,1)
  await click('Map aanmaken')
  await page.locator('.path strong').getByText(target.path,{exact:true}).waitFor()
  const folderRequest={source,destination,destdrive:library.id,name:'Proef',target:parent}
  assert.deepEqual(actions('destination/folder'),[folderRequest,folderRequest])
  await click('Map kiezen')
  await click('Hoofdmap')
  await click('Meer mappen laden')
  await click('Open '+top.path)
  await click('Open Archief')
  await click('Open Proef')
  await click('Deze map kiezen')
  await fits()
  await page.setViewportSize({width:1152,height:960})
  assert.equal(await page.getByRole('checkbox',{name:/Bestand /}).count(),0)
  await pick(page.getByRole('combobox',{name:'Opgeslagen profiel'}),'Oud profiel')
  await click('Profiel openen')
  await page.getByText(/Dit profiel bevat bestanden/).waitFor()
  assert.ok(await inventory.isDisabled())
  await page.getByRole('checkbox',{name:'Map Projecten',exact:true}).check()
  await page.getByLabel('Profielnaam').fill('Testprofiel')
  await click('Selectie opslaan')
  await page.getByText(/Actief profiel · Testprofiel/).waitFor()
  assert.deepEqual(actions('profiles').at(-1).target,target)
  assert.deepEqual(actions('save-profile')[0].target,target)
  assert.ok(!('target' in actions('children')[0]))
  assert.ok(!('target' in actions('counts')[0]))
  const dialog=page.getByRole('dialog',{name:'Kopie bevestigen'})
  for(const mode of ['Deelkopie','1-op-1-kopie']){
    const before=actions('sync').length
    if(before){
      await pick(type,mode)
      await pick(page.getByRole('combobox',{name:'Versies',exact:true}),'Alleen de huidige versie')
    }
    assert.equal(await page.locator('form .limits input[type=checkbox]').count(),0)
    await click('Kopie starten')
    await dialog.waitFor()
    const label=await dialog.innerText()
    assert.ok(label.includes(mode))
    assert.ok(label.includes(before?'Hoofdmap':target.path+'/Projecten'))
    if(!before)await page.keyboard.press('Escape')
    else await dialog.getByRole('button',{name:'Annuleren'}).click()
    await dialog.waitFor({state:'hidden'})
    assert.equal(actions('sync').length,before)
    await click('Kopie starten')
    let confirm
    submitting=new Promise(resolve=>{confirm=resolve})
    await dialog.getByRole('button',{name:'Nu starten'}).dblclick()
    await page.getByText('Kopie wordt aangevraagd…').waitFor()
    assert.ok(await inventory.isDisabled())
    confirm()
    await page.getByText(/Kopie synthetic/).first().waitFor()
    if(!before)await page.getByText(/De opdracht is ontvangen/).waitFor()
    await page.locator('#job-synthetic:focus').waitFor()
    assert.ok(await page.locator('#job-synthetic').evaluate(el=>el.getBoundingClientRect().top<innerHeight))
    assert.equal(actions('sync').length,before+1)
    assert.equal(actions('sync').at(-1).limits.trustImport,true)
  }
  const [partial,whole]=actions('sync')
  assert.deepEqual(partial.target,target)
  assert.equal(partial.scope.profile.id,'profile')
  assert.equal(partial.copyflow,'folders')
  assert.equal(partial.sync,'history')
  assert.equal(whole.copyflow,'whole')
  assert.equal(whole.sync,'current')
  assert.ok(!('target' in whole || 'scope' in whole))
  await pick(type,'Deelkopie')
  await click('Map kiezen')
  await click('Meer mappen laden')
  await click('Open '+top.path)
  await click('Deze map kiezen')
  stale=true
  await click('Map kiezen')
  await page.getByText(/De doelmap is intussen gewijzigd/).waitFor()
  assert.ok(await button('Deze map kiezen').isDisabled())
  stale=false
  await click('Mappen vernieuwen')
  await button('Open Archief').waitFor()
  await click('Annuleren')
  let release
  hold=new Promise(resolve=>{release=resolve})
  await click('Map kiezen')
  await page.getByText('Mappen ophalen…').waitFor()
  await click('Annuleren')
  await pick(page.getByRole('combobox',{name:'Doelbibliotheek'}),'Bestaand')
  release()
  hold=undefined
  await page.locator('.path strong').getByText('Hoofdmap').waitFor()
  assert.equal(await button('Open Archief').count(),0)
  denied=true
  await click('Map kiezen')
  await button('Aanmelden bij doeltenant').waitFor()
  assert.equal(await button('Map kiezen').count(),0)
  await click('Alle opdrachten')
  await page.getByText('Doelmap · '+target.path).waitFor()
  assert.deepEqual(errors,[])
  console.log('Verified empty destination, keyboard, uncertain writes, paging, subfolders, profiles, all copy modes, stale data, denial and 375px layout')
 }finally{await browser.close()}
}
run().catch(error=>{console.error(error);process.exitCode=1})

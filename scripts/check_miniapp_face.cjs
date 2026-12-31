// Реальный компонент в панели: настроение, реакции и просмотр всех эмоций.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {chromium}=require('playwright');
const {readMiniAppHtml}=require('./miniapp_fixture.cjs');
const root=path.join(__dirname,'../src/protogen_delta/miniapp/static');
const profile={user:{id:42,first_name:'Тест'},dominant_emotion:'радость',content_mode:'soft',roleplay_configuration:'male',roleplay_character:'',roleplay_fetishes:[],roleplay_preferences:'',roleplay_boundaries:'',delta_appearance:'',appearance_upload_enabled:true};
(async()=>{
 const browser=await chromium.launch({channel:process.env.MINIAPP_BROWSER_CHANNEL||undefined});
 try{
  const page=await browser.newPage({viewport:{width:375,height:850}});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>{window.Telegram={WebApp:{initData:'synthetic',ready(){},expand(){}}};});
  await page.route('https://delta.test/**',async route=>{
   const url=new URL(route.request().url());
   if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:readMiniAppHtml()});
   if(url.pathname==='/api/profile')return route.fulfill({json:profile});
   if(/^\/static\/delta-face-(head|paws)\.webp$/.test(url.pathname))return route.fulfill({contentType:'image/webp',body:fs.readFileSync(path.join(root,path.basename(url.pathname)))});
   return route.fulfill({status:404,body:''});
  });
  await page.route('https://telegram.org/**',r=>r.abort());
  await page.goto('https://delta.test/');
  const face=page.locator('header .delta-face');
  await page.waitForFunction(()=>document.querySelector('.delta-face').dataset.emotion==='happy');
  await face.click();
  const dialog=page.locator('#delta-face-dialog');assert(await dialog.isVisible());
  assert.equal(await dialog.locator('[data-face-emotion]').count(),12);
  for(const key of ['aroused','shy','laugh','sad','annoyed','curious','yes','no','wtf','overload']){
   await dialog.locator(`[data-face-emotion="${key}"]`).click();
   assert.equal(await dialog.locator('svg').getAttribute('data-emotion'),key);
   assert.equal(await face.getAttribute('data-emotion'),'happy','Просмотр не меняет настроение');
  }
  await page.emulateMedia({reducedMotion:'reduce'});
  await dialog.locator('[data-face-emotion="overload"]').click();
  await page.waitForFunction(()=>document.querySelector('#delta-face-dialog .overload').getAttribute('opacity')==='1');
  assert.equal(await dialog.locator('.face .overload,.face .display-labels').count(),0);
  await dialog.locator('[data-face-emotion="yes"]').click();
  assert(Number(await dialog.locator('.display-yes').getAttribute('opacity')) > .8);
  for(const key of ['aroused','shy']){
   await dialog.locator(`[data-face-emotion="${key}"]`).click();
   for(const layer of ['.cheeks','.blush-haze']){
    const opacity=Number(await dialog.locator(layer).getAttribute('opacity'));
    assert(key==='aroused'?opacity===0:opacity>0);
   }
  }
  await dialog.locator('[data-face-emotion="annoyed"]').click();
  assert((await dialog.locator('.anger-mark').getAttribute('transform')).includes('translate(548 505)'));
  assert.equal(await dialog.locator('.anger-mark').getAttribute('opacity'),'1');
  await dialog.locator('[data-face-emotion="yes"]').click();assert.equal(await dialog.locator('.face').getAttribute('opacity'),'0');
  assert(Number(await dialog.locator('.display-yes').getAttribute('opacity'))>.8);
  await dialog.locator('.delta-face-close').click();assert(await dialog.isHidden());
  await page.evaluate(()=>{DeltaFace.react('yes',350);DeltaFace.setMood('грусть');});
  assert.equal(await face.getAttribute('data-emotion'),'yes');
  await page.waitForFunction(()=>document.querySelector('.delta-face').dataset.emotion==='sad');
  await face.click();await page.keyboard.press('Escape');assert(await dialog.isHidden());
  for(const width of [320,375,560]){
   await page.setViewportSize({width,height:850});
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
   const box=await face.boundingBox();assert(box.x>=0&&box.x+box.width<=width);
  }
  profile.calm_face=true;
  await page.reload();
  await page.waitForFunction(()=>document.querySelector('#hello').textContent.includes('Тест'));
  assert.equal(await face.getAttribute('data-emotion'),'calm');
  profile.dominant_emotion='грусть';
  await page.reload();
  await page.waitForFunction(()=>document.querySelector('.delta-face').dataset.emotion==='sad');
  assert.deepEqual(errors,[]);
  console.log('Проверено: двенадцать эмоций, раздельный просмотр, знак у уха, надписи, возврат к настроению, Escape, узкий экран.');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});

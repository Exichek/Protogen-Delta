// Синтетические профили: настройка речи, сохранение, ошибки и сброс без Telegram/LLM.
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const html=require('./miniapp_fixture.cjs').readMiniAppHtml();
const profile={user:{id:42,first_name:'Тест'},content_mode:'soft',roleplay_active:false,roleplay_configuration:'male',roleplay_character:'',roleplay_preferences:'',roleplay_boundaries:'',roleplay_fetishes:[],delta_appearance:'',delta_species:null,delta_appearance_topics:[],appearance_upload_enabled:true,delta_appearance_profile:{personality:'',behavior:'',preferences:'',fetishes:'',boundaries:''}};
async function main(){
  const browser=await chromium.launch({headless:true,channel:process.env.MINIAPP_BROWSER_CHANNEL || undefined});
  const context=await browser.newContext({viewport:{width:430,height:800}});const errors=[];let checks=0;
  await context.route('**/*',route=>route.abort());
  try{
    const page=await context.newPage();page.on('pageerror',error=>errors.push(error.message));
    const setup=`<script>
      window.Telegram={WebApp:{initData:'synthetic',ready(){},expand(){}}};window.confirm=()=>true;
      window.profile=${JSON.stringify(profile)};window.calls=[];window.failure=false;window.deferred=false;
      window.fetch=async(url,options)=>{
        const body=options.body?JSON.parse(options.body):null;window.calls.push({url,method:options.method,body});
        if(window.failure)return {ok:false,status:409,text:async()=>'Сохранение не удалось'};
        if(options.method==='PATCH'){
          if(window.deferred)await new Promise(resolve=>window.resolveSave=resolve);
          Object.assign(window.profile,body);
        }
        if(options.method==='DELETE')window.profile.roleplay_active=false;
        return {ok:true,json:async()=>structuredClone(window.profile)};
      };
    </script>`;
    await page.setContent(html.replace(/<script src="https:\/\/telegram.org[^>]+><\/script>/,setup));
    await page.waitForFunction(()=>document.querySelector('#hello').textContent.includes('42'));
    assert.equal(await page.locator('#rp-allow-profanity,#content-mode').count(),0);checks++;
    await page.locator('#user-gender').selectOption('male');
    await page.locator('#rp-user-gender').selectOption('female');
    await page.waitForFunction(()=>window.profile.user_gender==='male' && window.profile.roleplay_user_gender==='female');
    await page.locator('#configuration').selectOption('female');
    await page.waitForFunction(()=>window.profile.roleplay_configuration==='female');
    assert.deepEqual(await page.evaluate(()=>window.calls.filter(x=>x.method==='PATCH').map(x=>Object.keys(x.body))),[['user_gender'],['roleplay_user_gender'],['roleplay_configuration']]);
    await page.evaluate(async()=>render(await api()));
    assert.equal(await page.locator('#user-gender').inputValue(),'male');
    assert.equal(await page.locator('#rp-user-gender').inputValue(),'female');
    await page.locator('#configuration').selectOption('male');checks++;
    await page.locator('#preferences').fill('черновик');await page.evaluate(()=>{window.failure=true;});await page.locator('#save').click();
    await page.waitForFunction(()=>document.querySelector('#status').textContent.includes('Сохранение не удалось'));
    assert.equal(await page.locator('#preferences').inputValue(),'черновик');assert(!await page.evaluate(()=>window.calls.some(x=>x.body && ('roleplay_allow_profanity' in x.body || 'content_mode' in x.body))));checks++;
    await page.evaluate(()=>{window.failure=false;window.deferred=true;});await page.locator('#save').click();
    await page.waitForFunction(()=>Boolean(window.resolveSave));assert(await page.locator('#clear-rp').isDisabled());assert(await page.locator('#preferences').isDisabled());checks++;
    await page.evaluate(()=>{window.deferred=false;window.resolveSave();});await page.waitForFunction(()=>document.querySelector('#status').textContent==='Сохранено.');
    assert(await page.locator('#clear-rp').isEnabled());checks++;
    assert.equal(await page.locator('#user-gender').inputValue(),'male');
    assert.equal(await page.locator('#rp-user-gender').inputValue(),'female');
    assert.equal(await page.evaluate(()=>window.profile.user_gender),'male');
    assert.equal(await page.evaluate(()=>window.profile.roleplay_user_gender),'female');checks++;
    await page.locator('#preferences').fill('новый черновик');
    await page.evaluate(()=>{window.profile.roleplay_active=true;document.dispatchEvent(new Event('visibilitychange'));});
    await page.waitForFunction(()=>document.querySelector('#rp-state').textContent==='Активна');
    assert.equal(await page.locator('#preferences').inputValue(),'новый черновик');checks++;
    await page.evaluate(()=>{window.profile.roleplay_active=false;});
    await page.locator('#tab-rp').click();
    await page.waitForFunction(()=>document.querySelector('#rp-state').textContent==='Выключена');
    assert.equal(await page.locator('#preferences').inputValue(),'новый черновик');checks++;
    await page.locator('#clear-rp').click();await page.waitForFunction(()=>document.querySelector('#status').textContent.includes('очищен'));
    assert.equal(await page.locator("#rp-state").innerText(),"Выключена");checks++;
    for(const width of [320,430,720,1280]){await page.setViewportSize({width,height:800});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));checks++;}
    assert.equal(errors.length,0,errors.join('\n'));console.log(JSON.stringify({checks,page_errors:0,external_requests:0,real_model_calls:0}));
  }finally{await browser.close();}
}
main().catch(error=>{console.error(error);process.exitCode=1;});

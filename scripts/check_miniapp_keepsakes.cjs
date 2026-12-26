const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');
const {readMiniAppHtml} = require('./miniapp_fixture.cjs');
const assetRoot = path.join(__dirname,'../src/protogen_delta/miniapp/static');
(async () => {
  const browser = await chromium.launch({channel:process.env.MINIAPP_BROWSER_CHANNEL || undefined});
  try {
    const page = await browser.newPage({viewport:{width:375,height:900}});
    const errors = []; page.on('pageerror', error => errors.push(error.message));
    await page.addInitScript(() => {window.nextConfirm=true; window.Telegram={WebApp:{initData:'test-init',ready(){},expand(){},showConfirm(text,callback){callback(window.nextConfirm);}}};});
    let entries=[], generation=0, sent=0, enabled=false;
    const malicious='<img src=x onerror=window.pwned=1>'+ 'a'.repeat(100)+'.txt';
    let notes=[{id:'n',title:malicious.slice(0,120),text:'<script>window.pwned=1</script>'+ 'x'.repeat(1500),source:'reading',reference:'project/docs/source-map.md',updated_at:1800000000}];
    await page.route('**/*', async route => {
      const request=route.request(), url=new URL(request.url()), path=url.pathname, method=request.method();
      if(url.hostname==='telegram.org')return route.fulfill({contentType:'application/javascript',body:''});
      if(path==='/')return route.fulfill({contentType:'text/html',body:readMiniAppHtml()});
      if(/^\/static\/delta-face-(head|paws)\.webp$/.test(path))return route.fulfill({contentType:'image/webp',body:fs.readFileSync(assetRoot+'/'+path.split('/').pop())});
      if(path.startsWith('/api/keepsakes')) {
        assert.equal(request.headers()['x-telegram-init-data'],'test-init');
        if(path==='/api/keepsakes') {
          if(method==='DELETE'){entries=[];generation++;}
          return route.fulfill({json:{entries,generation,limit:200,max_file_bytes:20971520,storage:'telegram'}});
        }
        if(path.endsWith('/file')){
          const options=JSON.parse(decodeURIComponent(request.headers()['x-keepsake-options']));
          assert.equal(options.generation,generation);
          assert.equal(request.postDataBuffer().toString(),'opaque file bytes');
          const entry={id:'a',name:options.name,description:options.description,size:17,mime:'application/octet-stream',source:'user',created_at:1800000000};entries.unshift(entry);
          return route.fulfill({json:{entry}});
        }
        if(path.endsWith('/note')){
          const data=request.postDataJSON();const entry={id:'b',name:data.title+'.txt',description:data.text,size:20,mime:'text/plain',source:'user',created_at:1800000001};entries.unshift(entry);
          return route.fulfill({json:{entry}});
        }
        if(path.endsWith('/read'))return route.fulfill({json:{readable:true,text:'1: <script>window.pwned=1</script>',notice:'Фрагмент файла.',truncated:true}});
        if(path.endsWith('/send')){sent++;return route.fulfill({json:{ok:true}});}
        if(method==='DELETE'){entries=entries.filter(entry=>!path.endsWith('/'+entry.id));generation++;return route.fulfill({json:{ok:true}});}
      }
      if(path==='/api/activity'){
        if(method==='PUT') enabled=request.postDataJSON().enabled;
        if(method==='DELETE') enabled=false;
        return route.fulfill({json:{enabled,attempts_today:0,daily_limit:1,interval_seconds:604800,next_at:1800000000,entries:[]}});
      }
      if(path.startsWith('/api/delta-notes')){
        assert.equal(request.headers()['x-telegram-init-data'],'test-init');
        if(method==='PUT'){
          assert.match(path,/^\/api\/delta-notes\/n\/(hide|show)$/);
          notes[0].hidden=path.endsWith('/hide');
        }
        if(method==='DELETE')notes=path==='/api/delta-notes'?[]:notes.filter(note=>!path.endsWith('/'+note.id));
        return route.fulfill({json:{entries:notes,limit:100}});
      }
      if(path==='/api/memory')return route.fulfill({json:{entries:[],levels:{'интерес':25},arousal:null,events:[],articles:false}});
      return route.fulfill({status:404,body:''});
    });
    await page.goto('https://delta.test/');
    await page.locator('#tab-chest').click();
    await page.getByText('Пока пусто.',{exact:false}).waitFor();
    await page.locator('#chest-file').setInputFiles({name:malicious,mimeType:'application/octet-stream',buffer:Buffer.from('opaque file bytes')});
    await page.locator('#chest-description').fill('<script>window.pwned=1</script>');
    await page.locator('#chest-upload').click();
    await page.getByText('Файл сохранён в Telegram и добавлен в шкатулку.',{exact:true}).waitFor();
    assert.equal(await page.locator('#chest-entries h3').textContent(),malicious);
    assert.equal(await page.evaluate(()=>window.pwned),undefined);
    await page.getByRole('button',{name:'Прочитать текст',exact:true}).click();
    await page.locator('#chest-preview').getByText('<script>',{exact:false}).waitFor();
    assert.equal(await page.evaluate(()=>window.pwned),undefined);
    await page.getByRole('button',{name:'Получить в чате',exact:true}).click();
    await page.waitForFunction(()=>document.querySelector('#chest-status').textContent.includes('отправлен'));
    assert.equal(sent,1);
    await page.locator('#chest-search').fill('нет совпадения');
    assert.equal(await page.locator('#chest-entries article').count(),0);
    await page.locator('#chest-search').fill('');
    for (const width of [320,375,1280]) {
      await page.setViewportSize({width,height:900});
      const layout=await page.evaluate(()=>({width:innerWidth,scrollWidth:document.documentElement.scrollWidth,overflow:[...document.querySelectorAll('#chest-panel *')].filter(el=>el.getBoundingClientRect().right>innerWidth||el.scrollWidth>el.clientWidth).slice(0,8).map(el=>el.id||el.tagName)}));
      assert(layout.scrollWidth<=layout.width,JSON.stringify(layout));
    }
    await page.setViewportSize({width:375,height:900});
    if(process.env.MINIAPP_SCREENSHOT)await page.screenshot({path:process.env.MINIAPP_SCREENSHOT,fullPage:true});
    await page.evaluate(()=>window.nextConfirm=false);
    await page.locator('#chest-clear').click();
    assert.equal(entries.length,1);
    await page.evaluate(()=>window.nextConfirm=true);
    await page.locator('#chest-clear').click();
    await page.getByText('Шкатулка очищена.',{exact:true}).waitFor();
    assert.equal(entries.length,0);
    await page.locator('#tab-memory').click();
    await page.locator('#activity-enabled').waitFor({state:'visible'});
    await page.waitForFunction(()=>!document.querySelector('#activity-enabled').disabled);
    await page.locator('#activity-enabled').check();
    await page.getByText('Включено · чтение раз в неделю.',{exact:false}).waitFor();
    assert(enabled);
    await page.locator('#activity-clear').click();
    await page.getByText('Выключено. Новые занятия не запускаются.',{exact:true}).waitFor();
    assert(!enabled);
    await page.locator('#delta-notes-entries h3').waitFor();
    assert.equal(await page.locator('#delta-notes-entries h3').textContent(),malicious.slice(0,120));
    assert.equal(await page.evaluate(()=>window.pwned),undefined);
    for(const width of [320,375,1280]){
      await page.setViewportSize({width,height:900});
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    }
    await page.evaluate(()=>window.nextConfirm=false);
    await page.getByRole('button',{name:'Не использовать в чате',exact:true}).click();
    await page.getByText('Скрыта от Дельты',{exact:false}).waitFor();
    await page.getByRole('button',{name:'Вернуть в разговор'}).click();
    assert.equal(notes[0].hidden,true);
    await page.evaluate(()=>window.nextConfirm=true);
    await page.getByRole('button',{name:'Вернуть в разговор'}).click();
    await page.getByRole('button',{name:'Не использовать в чате'}).waitFor();
    assert.equal(notes[0].hidden,false);
    await page.evaluate(()=>window.nextConfirm=false);
    await page.getByRole('button',{name:'Удалить заметку',exact:true}).click();
    assert.equal(notes.length,1);
    await page.evaluate(()=>window.nextConfirm=true);
    await page.getByRole('button',{name:'Удалить заметку',exact:true}).click();
    await page.getByText('Пока нет заметок.',{exact:false}).waitFor();
    assert.equal(notes.length,0);
    assert.deepEqual(errors,[]);
    console.log('Шкатулка: загрузка, чтение, выдача, поиск, XSS, очистка и 3 ширины; фоновые настройки — пройдены.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});

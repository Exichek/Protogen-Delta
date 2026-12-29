const assert=require("node:assert/strict");
const {chromium}=require("playwright");
const {readMiniAppHtml}=require("./miniapp_fixture.cjs");
(async()=>{
  const browser=await chromium.launch({channel:process.env.MINIAPP_BROWSER_CHANNEL||undefined});
  try {
    let arousal=80, calm=false;
    const page=await browser.newPage({viewport:{width:375,height:700}});
    await page.route("https://delta.test/**",async route=>{
      const path=new URL(route.request().url()).pathname;
      if(path==="/")return route.fulfill({contentType:"text/html",body:readMiniAppHtml()});
      if(path==="/api/memory")return route.fulfill({json:{entries:[{label:"Общий момент",value:"Маяк"}],levels:{"интерес":45},calm_face:calm,arousal,events:[],articles:true}});
      if(path==="/api/memory/articles"){
        assert.deepEqual(route.request().postDataJSON(),{enabled:false});
        return route.fulfill({json:{enabled:false}});
      }
      return route.fulfill({status:404,body:""});
    });
    await page.goto("https://delta.test/");
    await page.locator("#tab-memory").click();
    await page.getByText("Общий момент — Маяк").waitFor();
    assert.equal(await page.locator("#delta-feeling").textContent(),"Сейчас — интерес");
    assert(await page.locator('#delta-arousal').isVisible());
    assert.equal(await page.locator('#delta-arousal-meter').evaluate(el=>el.value),80);
    assert.equal(await page.locator('#delta-arousal-value').textContent(),'80%');
    await page.locator("#delta-arousal summary").click();
    assert(await page.getByText(/Дельта отвечает теплее и смелее/).isVisible());
    assert(!/[%0-9]/.test(await page.locator('#delta-arousal details').textContent()));
    assert.equal(await page.locator("#memory-panel audio,#delta-voice").count(),0);
    const face=page.locator("main > header > .delta-face");
    await page.waitForFunction(()=>document.querySelector('.delta-face').dataset.emotion==='curious');
    assert.equal(await face.getAttribute("data-emotion"),"curious");
    for (const [quiet, expected] of [[true, "calm"], [false, "curious"]]) {
      calm=quiet;
      await page.locator("#delta-refresh").click();
      await page.waitForFunction(key=>document.querySelector(".delta-face").dataset.emotion===key,expected);
      assert.equal(await page.locator("#delta-feeling").textContent(),"Сейчас — интерес");
    }
    for(const width of [320,375,560]){
      await page.setViewportSize({width,height:700});
      const box=await face.boundingBox(), title=await page.locator("header h1").boundingBox();
      assert.ok(box && title && box.x>=title.x+title.width && box.x+box.width<=width);
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    }
    arousal=0;
    await page.locator('#delta-refresh').click();
    await page.waitForFunction(()=>document.querySelector('#delta-arousal-value').textContent==='0%');
    assert(await page.locator('#delta-arousal').isVisible());
    arousal=null;
    await page.locator('#delta-refresh').click();
    await page.locator('#delta-arousal').waitFor({state:'hidden'});
    assert(!await page.getByText(/Дельта отвечает теплее и смелее/).isVisible());
    await page.locator("#delta-articles").uncheck();
    await page.getByText("Сохранено.",{exact:true}).waitFor();
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});

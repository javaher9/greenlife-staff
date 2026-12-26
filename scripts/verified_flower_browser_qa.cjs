'use strict';
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const fs=require('node:fs');
const path=require('node:path');
const html=fs.readFileSync(process.argv[2],'utf8');
const output=process.argv[3];
(async()=>{
  const browser=await chromium.launch({headless:true});
  try {
    for(const [name,width,height] of [['desktop',1440,900],['mobile',390,844],['fold',690,780]]) {
      const page=await browser.newPage({viewport:{width,height}});
      await page.setContent(html);
      const panel=page.locator('.verified-flower-panel');
      await panel.waitFor();
      assert.match(await panel.innerText(), /فروش منتسب به گل‌ها/);
      await panel.locator('summary').click();
      assert.match(await panel.innerText(), /بدون نوبت و لید مستند/);
      assert(await panel.locator('details').evaluate(e=>e.open));
      assert(await panel.evaluate(e=>e.scrollWidth<=e.clientWidth+2), name+' panel overflow');
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth+2),name+' whole page overflow');
      await panel.screenshot({path:path.join(output,name+'.png')});
      await page.close();
    }
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1});

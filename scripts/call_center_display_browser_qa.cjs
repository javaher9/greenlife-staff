const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {chromium}=require('playwright');
const html=fs.readFileSync(process.argv[2],'utf8');
const output=process.argv[3];
const svg='<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="#34585c"/><circle cx="50" cy="34" r="19" fill="#abd7c9"/><rect x="22" y="58" width="56" height="42" rx="20" fill="#abd7c9"/></svg>';
(async()=>{
const browser=await chromium.launch({headless:true});
try{
for(const [label,width,height] of [['full-hd',1920,1080],['desk',1366,768],['phone',390,844]]){
const page=await browser.newPage({viewport:{width,height}});
await page.route('http://wall.test/**',async route=>{
const target=new URL(route.request().url());
if(target.pathname.startsWith('/call-center/display/photo/'))return route.fulfill({contentType:'image/svg+xml',body:svg});
if(target.pathname==='/')return route.fulfill({contentType:'text/html; charset=utf-8',body:html});
return route.fulfill({status:404,body:''});
});
await page.goto('http://wall.test/');
await page.locator('.flower-card').first().waitFor();
// Exclude only the explicitly requested calendar day labels, not any metric.
const visibleText=await page.locator('body').evaluate(el=>{const axis=el.querySelector('#calendar-axis'),old=axis.style.display;axis.style.display='none';const text=el.innerText;axis.style.display=old;return text});
assert.equal(/[0-9۰-۹٠-٩]/.test(visibleText.replace(/<?\d+(?:\.\d+)?%/g,'')),false,'only percentages and calendar labels may appear; no monetary amounts or numeric counts');
const days=await page.locator('#calendar-axis span').evaluateAll(els=>els.map(e=>({value:Number(e.textContent),x:e.getBoundingClientRect().x})));
assert(days.length>=29&&days.length<=31);assert.equal(days[0].value,1);assert.equal(days.at(-1).value,days.length);assert(days.every((day,i)=>i===0||day.x>days[i-1].x));
assert.equal(await page.locator('#calendar-axis [aria-current=date]').count(),1);
for(const [id,pct] of [['team','teampercent'],['teamday','daypercent'],['appointments','appercent']]){const ratio=await page.locator('#'+id).evaluate((e,pct)=>({fill:e.getBoundingClientRect().width/(e.parentElement.clientWidth||1)*100,expected:Number.parseFloat(document.getElementById(pct).textContent)}),pct);if(Number.isFinite(ratio.expected))assert.ok(Math.abs(ratio.fill-Math.min(100,ratio.expected))<2,id+' progress must match numeric percent '+JSON.stringify(ratio));}
assert.equal(await page.locator('.branch .wall-dial-svg').count(),4);
assert.equal(await page.locator('.branch.call-center .wall-dial-svg .band').count(),5);
assert.equal(await page.locator('.branch .wall-dial-svg .band').count(),20);
assert.equal(await page.locator('.flower-day').count(),await page.locator('.flower-card').count());
assert(await page.locator('.target-track').count()>0);
assert.equal(await page.locator('#curve-lines polyline').count(),4);
assert.equal(await page.locator('#curve-lines polyline.gold').count(),1);
assert(await page.locator('.flower-photo img').count()>0);
await page.screenshot({path:path.join(output,label+'.png'),fullPage:true});
const size=await page.evaluate(()=>({sections:[...document.querySelectorAll('main>*,.top-row>*,.lower>*,.bottom-row>*')].map(e=>({class:e.className,h:e.getBoundingClientRect().height})),w:document.documentElement.scrollWidth,h:document.documentElement.scrollHeight,vw:innerWidth,vh:innerHeight,overflow:[...document.querySelectorAll('main *')].map(e=>({t:e.tagName,c:e.className,r:e.getBoundingClientRect().right})).filter(x=>x.r>innerWidth+2).slice(0,10)}));
assert(size.w<=size.vw+2,label+' horizontal overflow '+JSON.stringify(size));
if(label!=='phone')assert(size.h<=size.vh+10,label+' vertical overflow: '+JSON.stringify(size));
await page.close();
}
}finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1});

const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {chromium}=require('playwright');
const html=fs.readFileSync(process.argv[2],'utf8');
// Only the isolated browser fixture: display all stage and comparison states.
// The original server response is still separately verified by Django tests.
const fixture=html.replace(/(<script id="wall-initial" type="application\/json">)([\s\S]*?)(<\/script>)/,(_,a,b,c)=>{
  const data=JSON.parse(b);const stages=['neutral','floor','one','two','unset','neutral','neutral'];
  const labels=['در مسیر هدف','کف فروش محقق شد','تارگت اول محقق شد','تارگت دوم محقق شد','هدف تنظیم نشده','در مسیر هدف','در مسیر هدف'];
  for(const [i,f] of data.flowers.entries()){
    f.stage=stages[i];f.stage_label=labels[i];
    if(i<4)f.comparison={day:'5',current:['35%','82%','103%','125%'][i],previous:['30%','90%','103%','85%'][i],delta:['5','8','0','40'][i],tone:['up','down','equal','up'][i]};
  }
  data.team_pulse={overdue:'3',conversion:'42%'};
  return a+JSON.stringify(data)+c;
});
const output=process.argv[3];
const svg='<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="#34585c"/><circle cx="50" cy="34" r="19" fill="#abd7c9"/><rect x="22" y="58" width="56" height="42" rx="20" fill="#abd7c9"/></svg>';
(async()=>{
const browser=await chromium.launch({headless:true,...(process.env.WALL_CHROMIUM_EXECUTABLE?{executablePath:process.env.WALL_CHROMIUM_EXECUTABLE}:{})});
try{
for(const [label,width,height] of [['wide-tv',2048,1152],['full-hd',1920,1080],['desk',1366,768],['phone',390,844]]){
const page=await browser.newPage({viewport:{width,height}});
await page.clock.install();
let boardMessage='';
await page.route('http://wall.test/**',async route=>{
const target=new URL(route.request().url());
if(target.pathname==='/call-center/display/message/')return route.fulfill({contentType:'application/json; charset=utf-8',body:JSON.stringify({text:boardMessage})});
if(target.pathname.startsWith('/call-center/display/photo/'))return route.fulfill({contentType:'image/svg+xml',body:svg});
if(target.pathname==='/')return route.fulfill({contentType:'text/html; charset=utf-8',body:fixture});
return route.fulfill({status:404,body:''});
});
await page.goto('http://wall.test/');
await page.locator('.flower-card').first().waitFor();
// Only calendar labels and today aggregate appointment counts are approved exceptions.
const visibleText=await page.locator('body').evaluate(el=>{const nodes=[...el.querySelectorAll('#calendar-axis,#appointment-total,#outcome-legend,#team-overdue')];const old=nodes.map(n=>n.style.display);nodes.forEach(n=>n.style.display='none');const text=el.innerText;nodes.forEach((n,i)=>n.style.display=old[i]);return text});
assert.equal(/[0-9۰-۹٠-٩]/.test(visibleText.replace(/<?\d+(?:\.\d+)?%/g,'').replace(/تا روز \d{1,2}:/g,'').replace(/\d+ واحد درصد/g,'')),false,'only percentages, calendar labels, and aggregate today appointment counts may appear');
const days=await page.locator('#calendar-axis span').evaluateAll(els=>els.map(e=>({value:Number(e.textContent),x:e.getBoundingClientRect().x})));
assert(days.length>=29&&days.length<=31);assert.equal(days[0].value,1);assert.equal(days.at(-1).value,days.length);assert(days.every((day,i)=>i===0||day.x>days[i-1].x));
assert.equal(await page.locator('#calendar-axis [aria-current=date]').count(),1);
for(const [id,pct] of [['team','teampercent'],['teamday','daypercent']]){const ratio=await page.locator('#'+id).evaluate((e,pct)=>({fill:e.getBoundingClientRect().width/((e.parentElement.clientWidth||1)*(e.parentElement.getBoundingClientRect().width/(e.parentElement.offsetWidth||1)))*100,expected:Number.parseFloat(document.getElementById(pct).textContent)}),pct);if(Number.isFinite(ratio.expected))assert.ok(Math.abs(ratio.fill-Math.min(100,ratio.expected))<2,id+' progress must match numeric percent '+JSON.stringify(ratio));}
assert.deepEqual((await page.locator('.flower-name').allTextContents()).sort(),['ارغوان','بنفشه','خورشیدی','لاله','نرگس','گندم','یاسمن'].sort());
assert.equal(await page.locator('#appointment-total').innerText(),'12');
const outcomeCounts=await page.locator('#outcome-legend b').allTextContents();assert.deepEqual(outcomeCounts,['6','2','3','1']);
const segments=await page.locator('#outcome-bar span').evaluateAll(es=>es.map(e=>({count:Number(e.dataset.count),width:e.getBoundingClientRect().width,parent:e.parentElement.clientWidth*(e.parentElement.getBoundingClientRect().width/(e.parentElement.offsetWidth||1)),status:e.dataset.status,color:getComputedStyle(e).backgroundColor})));
assert.equal(segments.length,4);assert.equal(new Set(segments.map(x=>x.color)).size,4);
for(const seg of segments)assert.ok(Math.abs(seg.width/seg.parent-seg.count/12)<.02,'slice must match aggregate count');
assert.equal(await page.locator('.branch .wall-dial-svg').count(),4);
assert.equal(await page.locator('.branch.call-center .wall-dial-svg .band').count(),5);
assert.equal(await page.locator('.branch .wall-dial-svg .band').count(),20);
assert.equal(await page.locator('.flower-day').count(),await page.locator('.flower-card').count());
assert.equal(await page.locator('.flower-compare').count(),7);
assert.match(await page.locator('#team-overdue').innerText(),/^(?:\d+|—)$/);
assert.equal(await page.locator('#team-conversion').innerText(),'42%');
assert.equal(await page.locator('#team-overdue').innerText(),'3');
assert.equal(await page.locator('.flower-compare .up').count(),2);
assert.equal(await page.locator('.flower-compare .down').count(),1);
assert.equal(await page.locator('.flower-compare .equal').count(),1);
for(const [stage,color] of [['floor','rgb(80, 196, 156)'],['one','rgb(103, 170, 251)'],['two','rgb(182, 139, 231)']])assert.equal(await page.locator('.stage-'+stage+' .flower-photo').evaluate(e=>getComputedStyle(e).borderTopColor),color);
const rim=await page.locator('.flower-card .flower-photo').first().evaluate(e=>parseFloat(getComputedStyle(e).borderTopWidth)*(e.getBoundingClientRect().width/(e.offsetWidth||1)));assert(rim>=1.5&&rim<=3.5,'stage photo rim remains visible at actual viewport scale: '+rim);
assert(await page.locator('.target-track').count()>0);
const todayDay=Number(await page.locator('#calendar-axis [aria-current=date]').innerText());
const lastDay=days.length;
assert.equal(await page.locator('#curve-lines polyline.actual').count(),todayDay>1?4:0);
assert.equal(await page.locator('#curve-lines polyline.future').count(),todayDay<lastDay?4:0);
assert.equal(await page.locator('#curve-lines polyline.gold').count(),(todayDay>1?1:0)+(todayDay<lastDay?1:0));
const parts=await page.locator('#curve-lines polyline').evaluateAll(es=>es.map(e=>({c:e.getAttribute('class'),pts:e.getAttribute('points').split(' '),dash:getComputedStyle(e).strokeDasharray})));
for(const part of parts){if(part.c.includes('future')){assert.equal(part.pts.length,lastDay-todayDay+1);assert.notEqual(part.dash,'none');}else {assert.equal(part.pts.length,todayDay);assert.equal(part.dash,'none');}}
for(const color of ['mint','cyan','plum','gold']){const actual=parts.find(p=>p.c.includes(color)&&p.c.includes('actual')),future=parts.find(p=>p.c.includes(color)&&p.c.includes('future'));if(actual&&future)assert.equal(actual.pts.at(-1),future.pts[0]);}
assert.equal(await page.locator('#resolved-arrival-percent').innerText(),'75%');
const leaderSize=await page.locator('#daily .leader.leading .flower-photo').first().evaluate(el=>el.getBoundingClientRect().width);
const monthSize=await page.locator('#monthly .leader.leading .flower-photo').first().evaluate(el=>el.getBoundingClientRect().width);
assert(leaderSize>monthSize,'today leader should be visibly larger');
const avatars=await page.locator('.flower-photo').evaluateAll(es=>es.map(e=>({w:e.getBoundingClientRect().width,h:e.getBoundingClientRect().height,r:getComputedStyle(e).borderTopLeftRadius})));
assert(avatars.length>0&&avatars.every(a=>Math.abs(a.w-a.h)<1&&parseFloat(a.r)<30),'all staff photos must be square with soft corners');
assert.equal(await page.locator('#doctor').evaluate(el=>getComputedStyle(el).borderTopLeftRadius),'50%');
assert(await page.locator('.flower-photo img').count()>0);
await page.screenshot({path:path.join(output,label+'.png'),fullPage:true});
const size=await page.evaluate(()=>({sections:[...document.querySelectorAll('main>*,.top-row>*,.lower>*,.bottom-row>*')].map(e=>({class:e.className,h:e.getBoundingClientRect().height})),w:document.documentElement.scrollWidth,h:document.documentElement.scrollHeight,vw:innerWidth,vh:innerHeight,overflow:[...document.querySelectorAll('main *')].map(e=>({t:e.tagName,c:e.className,r:e.getBoundingClientRect().right})).filter(x=>x.r>innerWidth+2).slice(0,10)}));
assert(size.w<=size.vw+2,label+' horizontal overflow '+JSON.stringify(size));
if(label!=='phone')assert(size.h<=size.vh+10,label+' vertical overflow: '+JSON.stringify(size));

// Live management message takes the center panel's unused space, not a new row.
assert.equal(await page.locator('#wall-message').isVisible(),false);
assert.equal(await page.locator('#wall-message-draft').count(),0);
boardMessage='با هم امروز بهتر می‌شویم';
await page.clock.runFor(5100);
await page.locator('#wall-message').waitFor({state:'visible'});
assert.equal(await page.locator('#wall-message-text').textContent(),boardMessage);
const boardLayout=await page.evaluate(()=>{
  const board=document.querySelector('#wall-message'), text=document.querySelector('#wall-message-text');
  const panel=board.parentElement, gauges=panel.querySelector('#branches');
  return {board:board.getBoundingClientRect().toJSON(),gauges:gauges.getBoundingClientRect().toJSON(),
    font:parseFloat(getComputedStyle(text).fontSize)*(text.getBoundingClientRect().width/(text.offsetWidth||1)),
    panel:panel.getBoundingClientRect().toJSON(),h:document.documentElement.scrollHeight,w:document.documentElement.scrollWidth,
    vh:innerHeight,vw:innerWidth};
});
assert(boardLayout.board.top>=boardLayout.gauges.bottom-1,'message below center cards');
assert(boardLayout.board.bottom<=boardLayout.panel.bottom+1,'message stays within center panel');
assert(boardLayout.font>=20,'management message is large at actual scale '+JSON.stringify(boardLayout));
assert(boardLayout.w<=boardLayout.vw+2,'message horizontal overflow '+JSON.stringify(boardLayout));
if(label!=='phone')assert(boardLayout.h<=boardLayout.vh+10,label+' message vertical overflow '+JSON.stringify(boardLayout));
await page.screenshot({path:path.join(output,label+'-management-message.png'),fullPage:true});
boardMessage='همکاران عزیز لطفاً امروز با تمرکز کامل برای همراهی با یکدیگر تلاش کنید و موفق باشید';
await page.clock.runFor(5100);
await page.waitForFunction(t=>document.querySelector('#wall-message-text').textContent===t,boardMessage);
const longLayout=await page.evaluate(()=>({w:document.documentElement.scrollWidth,h:document.documentElement.scrollHeight,vw:innerWidth,vh:innerHeight}));
assert(longLayout.w<=longLayout.vw+2,'long message horizontal overflow '+JSON.stringify(longLayout));
if(label!=='phone')assert(longLayout.h<=longLayout.vh+10,'long message vertical overflow '+JSON.stringify(longLayout));
boardMessage='نمونه <img src=x onerror=alert(1)>';
await page.clock.runFor(5100);
await page.waitForFunction(t=>document.querySelector('#wall-message-text').textContent===t,boardMessage);
assert.equal(await page.locator('#wall-message img').count(),0);
boardMessage='';
await page.clock.runFor(5100);
await page.locator('#wall-message').waitFor({state:'hidden'});
assert.equal(await page.locator('#wall-message-text').textContent(),'');
await page.close();
}
}finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1});

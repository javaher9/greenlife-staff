/* Browser checks run only against the disposable, seeded CI application. */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');

const fixturePath = process.argv[2];
const output = path.resolve(process.argv[3] || 'qa-artifacts');
if (process.env.RECRUITMENT_UI_QA !== '1' || !fixturePath) {
  throw new Error('RECRUITMENT_UI_QA=1 and an isolated fixture are required.');
}
const fixture = JSON.parse(fs.readFileSync(fixturePath, 'utf8'));
const origin = 'http://127.0.0.1:8010';
const workspacePath = '/management/recruitment/';
fs.mkdirSync(output, {recursive:true});

async function assertNoOverflow(page, label) {
  const result = await page.evaluate(() => ({
    viewport:document.documentElement.clientWidth,
    content:document.documentElement.scrollWidth,
    dialog:document.querySelector('#rh-dialog')?.open
      ? document.querySelector('#rh-dialog').getBoundingClientRect().toJSON() : null,
  }));
  if (result.content > result.viewport + 2) {
    result.overflowElements = await page.evaluate(() => [...document.querySelectorAll('body *')]
      .map(el=>({el,rect:el.getBoundingClientRect(),css:getComputedStyle(el)}))
      .filter(({rect,css})=>rect.width>0 && rect.height>0 && css.visibility!=='hidden'
        && (rect.left < -2 || rect.right > document.documentElement.clientWidth+2))
      .slice(0,25).map(({el,rect,css})=>({tag:el.tagName,id:el.id,classes:el.className,
        left:rect.left,right:rect.right,width:rect.width,minWidth:css.minWidth,
        display:css.display,overflowX:css.overflowX,position:css.position})));
  }
  assert(result.content <= result.viewport + 2, `${label}: page overflow ${JSON.stringify(result)}`);
  if (result.dialog) {
    assert(result.dialog.left >= -1 && result.dialog.right <= result.viewport+1,
      `${label}: dialog falls outside viewport ${JSON.stringify(result)}`);
  }
}

async function waitReady(page) {
  await page.locator('#recruitment-workspace').waitFor();
  await page.waitForFunction(() =>
    document.querySelector('#rh-content')?.getAttribute('aria-busy') !== 'true'
    && !document.querySelector('#rh-content .rh-loading'));
  await page.evaluate(() => Promise.race([
    document.fonts.ready, new Promise(resolve=>setTimeout(resolve,2000)),
  ]));
}

async function select(page, name, value) {
  await page.locator(`#rh-dialog [name="${name}"]`).selectOption(String(value));
}

async function fill(page, name, value) {
  await page.locator(`#rh-dialog [name="${name}"]`).fill(String(value));
}

async function submit(page, suffix, expectedStatus=200, formKind=null) {
  const responsePromise=page.waitForResponse(response =>
    response.url() === origin + workspacePath + 'api/' + suffix
    && response.request().method() === 'POST');
  const selector=formKind ? `#rh-dialog form[data-form="${formKind}"] button[type="submit"]`
    : '#rh-dialog form button[type="submit"]';
  const submittedForm=await page.locator(selector).first().evaluateHandle(button=>button.closest('form'));
  await page.locator(selector).first().click();
  const response=await responsePromise;
  const data=await response.json();
  assert.equal(response.status(),expectedStatus,JSON.stringify(data));
  assert.equal(data.ok,expectedStatus>=200 && expectedStatus<300,JSON.stringify(data));
  // A response arrives before the UI finishes its follow-up refresh/render.
  await page.waitForFunction(form=>!form.isConnected || form.dataset.busy!=='1',submittedForm);
  await submittedForm.dispose();
  return data;
}

async function closeDialog(page) {
  await page.keyboard.press('Escape');
  await page.waitForFunction(()=>!document.querySelector('#rh-dialog').open);
}

// Guard the shared executive sidebar on near-square touch devices without
// changing the accepted S9, cover-screen or desktop geometry.
async function assertFoldExecutiveNavigation(browser) {
  const compactQuery = '(min-width:640px) and (max-width:1050px) and (min-aspect-ratio:4/5) and (max-aspect-ratio:6/5) and (any-pointer:coarse)';
  const sizes = [
    ['fold6', 690, 780, true, true],
    ['fold7', 738, 740, true, true],
    ['fold-wide', 840, 830, true, true],
    ['s9-portrait', 800, 1280, true, false],
    ['s9-landscape', 1280, 800, true, false],
    ['s9-scaled-portrait', 960, 1536, true, false],
    ['cover', 390, 844, true, false],
    ['desktop', 1440, 1000, false, false]
  ];
  for (const [label,width,height,touch,compact] of sizes) {
    const context = await browser.newContext({viewport:{width,height},
      deviceScaleFactor:1,hasTouch:touch,isMobile:touch,locale:'fa-IR'});
    try {
      await context.addCookies([fixture.cookie]);
      const p = await context.newPage();
      await p.goto(origin+'/shifts/today/',{waitUntil:'domcontentloaded'});
      await p.locator('.app-sidebar .gl-grouped-nav').waitFor({state:'attached'});
      assert.equal(await p.evaluate(q=>matchMedia(q).matches,compactQuery),compact,label+': media guard');
      const groups = p.locator('.gl-grouped-nav .gl-nav-group');
      assert(await groups.count()>0,label+': navigation groups missing');
      const first=groups.first();
      if (!(await first.evaluate(el=>el.open))) await first.evaluate(el=>{el.open=true});
      await p.waitForFunction(()=>document.querySelector('.gl-nav-group').open);
      if (compact) {
        // The rail must also be visible above the page, not just have correct internal geometry.
        await first.locator('summary').scrollIntoViewIfNeeded();
        const shell=await p.evaluate(()=>{
          const side=document.querySelector('.app-sidebar'), main=document.querySelector('.app-main');
          const summary=document.querySelector('.gl-nav-group summary');
          const sr=side.getBoundingClientRect(), mr=main.getBoundingClientRect(), r=summary.getBoundingClientRect();
          const target=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
          return {visible:!!target&&summary.contains(target),right:Math.abs(sr.right-innerWidth),overlap:Math.max(0,mr.right-sr.left)};
        });
        assert(shell.visible&&shell.right<=1&&shell.overlap<=1,label+': sidebar obscured or overlaps content '+JSON.stringify(shell));
        // Inspect actual rendered links, not only document overflow hidden by the sidebar.
        for (const g of await groups.all()) {
          await g.evaluate(el=>{el.open=true});
          await g.locator('.gl-nav-children').waitFor({state:'visible'});
          const problems = await g.evaluate(el=>{
            const wrap=el.querySelector('.gl-nav-children'), bounds=wrap.getBoundingClientRect();
            const result=[];
            const outside=(rect,outer)=>rect.left<outer.left-1||rect.right>outer.right+1;
            if(wrap.scrollWidth>wrap.clientWidth+1) result.push('submenu scroll overflow');
            for(const a of wrap.querySelectorAll(':scope > a')){
              const box=a.getBoundingClientRect();
              if(outside(box,bounds)||a.scrollWidth>a.clientWidth+1) result.push('row: '+a.textContent.trim());
              for(const child of a.children) {
                const rect=child.getBoundingClientRect();
                if(rect.width>0&&(outside(rect,box)||child.scrollWidth>child.clientWidth+1)) result.push('label: '+child.textContent.trim());
              }
              for(const node of a.childNodes) if(node.nodeType===Node.TEXT_NODE&&node.textContent.trim()){
                const range=document.createRange();range.selectNodeContents(node);
                for(const rect of range.getClientRects()) if(outside(rect,box)) result.push('text: '+node.textContent.trim());
              }
            }
            return result;
          });
          assert.deepEqual(problems,[],label+': overflow');
        }
        await first.evaluate(el=>{el.open=true});
        await first.locator('.gl-nav-children').waitFor({state:'visible'});
        await first.locator('summary').scrollIntoViewIfNeeded();
        await p.screenshot({path:path.join(output,'fold-screen-'+label+'.png')});
        await p.locator('.app-sidebar').screenshot({path:path.join(output,'fold-sidebar-'+label+'.png')});
      } else {
        // Delete only the new scoped CSS rule from this disposable browser, then
        // compare the layout: outside the intended geometry it must do nothing.
        const unchanged = await p.evaluate(()=>{
          const snapshot=()=>[...document.querySelectorAll('.app-sidebar,.app-main,.gl-nav-group,.gl-nav-group summary,.gl-nav-children,.gl-nav-children>a')].map(el=>{
            const r=el.getBoundingClientRect(),s=getComputedStyle(el);
            return [r.x,r.y,r.width,r.height,s.display,s.fontSize,s.padding,s.whiteSpace];
          });
          const before=JSON.stringify(snapshot());
          const sheet=[...document.styleSheets].find(s=>s.href?.includes('executive-nav-v1.css'));
          if(!sheet) throw Error('navigation stylesheet missing');
          const rules=[...sheet.cssRules].map((r,i)=>r.conditionText?.replace(/\s/g,'').includes('min-aspect-ratio:4/5')?i:-1).filter(i=>i>=0);
          if(rules.length!==2) throw Error('Fold media rules missing');
          rules.reverse().forEach(i=>sheet.deleteRule(i));
          return before===JSON.stringify(snapshot());
        });
        assert(unchanged,label+': layout changed outside Fold scope');
      }
      console.log('Executive navigation verified:',label);
    } finally { await context.close(); }
  }
}

// Evergreen intake is exercised against the same disposable PostgreSQL CI fixture.
async function assertEvergreen(browser) {
  const publicContext=await browser.newContext({locale:'fa-IR',timezoneId:'Asia/Tehran'});
  const staffContext=await browser.newContext({locale:'fa-IR',timezoneId:'Asia/Tehran'});
  const employeeContext=await browser.newContext({locale:'fa-IR'});
  const errors=[];
  async function makePage(ctx) {
    const p=await ctx.newPage();
    p.on('pageerror',e=>errors.push(e.message));
    p.on('response',r=>{if(r.url().startsWith(origin)&&r.status()>=500)errors.push(r.status()+' '+r.url());});
    return p;
  }
  try {
    await staffContext.addCookies([fixture.cookie]);
    await employeeContext.addCookies([fixture.employee_cookie]);
    const pub=await makePage(publicContext), staff=await makePage(staffContext), employee=await makePage(employeeContext);
    const publicUrl=origin+'/careers/?utm_source=instagram&utm_content=greenlifeclinics';
    const applicant='متقاضی ساختگی فرم دائمی';
    const sizes=[['small',320,740],['phone',390,844],['tablet',820,1180],['tablet-landscape',1280,800],['desktop',1440,1000],['wide',2048,1100]];
    await pub.goto(publicUrl,{waitUntil:'domcontentloaded'});
    await pub.locator('#general-talent-form').waitFor();
    assert.equal(await pub.locator('input[name="roles"][value="doctor"]').count(),1,'unadvertised doctor role missing');
    for(const [label,width,height] of sizes){
      await pub.setViewportSize({width,height});
      await assertNoOverflow(pub,'evergreen public '+label);
      await pub.screenshot({path:path.join(output,'evergreen-public-'+label+'.png'),fullPage:true});
    }
    await pub.locator('[name="name"]').fill(applicant);
    await pub.locator('[name="phone"]').fill('09000000887');
    await pub.locator('input[name="roles"][value="doctor"]').check();
    await pub.locator('input[name="roles"][value="call_center"]').check();
    await pub.locator('input[name="branches"]').first().check();
    await pub.locator('[name="intro"]').fill('شرح ساختگی صرفاً برای آزمون مرورگر');
    await pub.locator('[name="salary"]').fill('15000000');
    await pub.locator('[name="consent"]').check();
    await pub.locator('#general-talent-form button[type="submit"]').click();
    await pub.getByRole('heading',{name:'درخواست شما دریافت شد'}).waitFor();
    await staff.goto(origin+workspacePath,{waitUntil:'domcontentloaded'});
    await staff.locator('.talent-bank').waitFor();
    assert.equal(await staff.locator('button[data-copy]').count(),2,'source-specific evergreen links missing');
    const row=staff.locator('.talent-table tbody tr').filter({hasText:applicant});
    await row.waitFor();
    assert.match(await row.innerText(),/پزشک/);
    assert.match(await row.innerText(),/کال‌سنتر/);
    assert.match(await row.innerText(),/گرین‌لایف/);
    assert.equal(await row.count(),1);
    for(const [label,width,height] of sizes){
      await staff.setViewportSize({width,height});
      await assertNoOverflow(staff,'evergreen bank '+label);
      await staff.screenshot({path:path.join(output,'evergreen-bank-'+label+'.png'),fullPage:true});
    }
    await staff.locator('select[name="role"]').selectOption('doctor');
    await staff.locator('select[name="page_source"]').selectOption('greenlifeclinics');
    await staff.locator('.talent-filters button[type="submit"]').click();
    await row.waitFor();
    await row.getByRole('link',{name:'مشاهده ←'}).click();
    await staff.getByRole('heading',{name:applicant}).waitFor();
    const detailUrl=staff.url();
    assert.match(await staff.locator('.talent-bank').innerText(),/تأیید نشده/);
    await staff.locator('select[name="status"]').selectOption('contacted');
    await staff.getByRole('button',{name:'ثبت وضعیت پیگیری'}).click();
    await staff.locator('select[name="status"]').waitFor();
    assert.equal(await staff.locator('select[name="status"]').inputValue(),'contacted');
    await staff.screenshot({path:path.join(output,'evergreen-detail.png'),fullPage:true});
    const denied=await employee.goto(detailUrl);
    assert.ok(denied.status()===403||!employee.url().startsWith(detailUrl),'unauthorized employee opened candidate profile');
    assert.deepEqual(errors,[],'Evergreen frontend or server errors');
    console.log('Evergreen public multi-role intake, scoped management, filters, audit status and six responsive sizes passed.');
  } finally {
    await publicContext.close();await staffContext.close();await employeeContext.close();
  }
}

(async()=>{
  const browser=await chromium.launch({headless:true});
  const errors=[];
  const failures=[];
  let page;
  try {
    const context=await browser.newContext({viewport:{width:1440,height:1000},locale:'fa-IR',timezoneId:'Asia/Tehran'});
    await context.addCookies([fixture.cookie]);
    page=await context.newPage();
    page.on('pageerror',error=>errors.push(error.message));
    page.on('response',response=>{
      if (response.url().startsWith(origin) && response.status()>=500)
        failures.push(`${response.status()} ${response.url()}`);
    });
    await assertEvergreen(browser);
    await page.goto(origin+workspacePath+"?advanced=1",{waitUntil:'domcontentloaded'});
    await waitReady(page);
    assert.equal(await page.locator('#rh-title').textContent(),'استخدام');
    const management=page.locator('.gl-nav-group').filter({has:page.locator('summary').filter({hasText:'مدیریت'})});
    assert.equal(await management.locator(`a[href="${workspacePath}"]`).count(),1,
      'Recruitment must appear exactly once inside Management.');
    await page.evaluate(()=>{window.__recruitmentQaDocument='same-document';});
    await assertNoOverflow(page,'desktop initial');
    await page.screenshot({path:path.join(output,'01-desktop-positions.png'),fullPage:true});

    // All six views must switch within the current document.
    for(const tab of ['applications','followups','ads','onboarding','talent','jobs']) {
      await page.locator(`[data-tab="${tab}"]`).click();
      await waitReady(page);
      assert(await page.locator(`[data-tab="${tab}"]`).evaluate(el=>el.classList.contains('is-active')),
        `Tab ${tab} did not become active.`);
      assert.equal(await page.evaluate(()=>window.__recruitmentQaDocument),'same-document');
      await assertNoOverflow(page,`desktop tab ${tab}`);
    }

    // Native dialog close must restore focus to its opener.
    const createJob=page.locator('.rh-actions [data-action="create-job"]');
    await createJob.click();
    await page.locator('#rh-dialog[open]').waitFor();
    await closeDialog(page);
    assert(await createJob.evaluate(el=>el===document.activeElement),'Dialog focus did not return to opener.');

    await createJob.click();
    const title='هماهنگ‌کننده استخدام — آزمون مرورگر';
    await fill(page,'title',title);
    await select(page,'country',fixture.country_id);
    await select(page,'owner',fixture.user_id);
    await select(page,'organization','office');
    await select(page,'status','open');
    await fill(page,'headcount','1');
    await fill(page,'description','شرح کار آزمایشی برای کنترل ذخیره‌سازی فرم.');
    await fill(page,'requirements','دقت و پیگیری');
    await fill(page,'expected_outcomes','ثبت کامل اطلاعات و پیگیری به‌موقع');
    await fill(page,'salary_min','40000000');
    await fill(page,'salary_max','20000000');
    await submit(page,'jobs/',400);
    assert.equal(await page.locator('#rh-dialog [name="title"]').inputValue(),title,
      'Validation error erased entered data.');
    assert(await page.locator('#rh-dialog').evaluate(el=>el.open),'Invalid form closed prematurely.');
    await fill(page,'salary_max','50000000');
    const createdJob=await submit(page,'jobs/');
    assert(createdJob.job.id,'Job response omitted id.');
    await page.waitForFunction(()=>!document.querySelector('#rh-dialog').open);
    await waitReady(page);

    await page.locator('.rh-actions [data-action="create-application"]').click();
    await page.locator('#rh-dialog[open]').waitFor();
    await fill(page,'name','متقاضی آزمایشی مرورگر');
    await fill(page,'phone','۰۹۰۰۰۰۰۰۹۹۹');
    await select(page,'job',createdJob.job.id);
    await select(page,'owner',fixture.user_id);
    await fill(page,'next_action','تماس اولیه آزمایشی');
    const tomorrow=new Date(Date.now()+86400000);
    await fill(page,'next_action_at',tomorrow.toISOString().slice(0,16));
    await fill(page,'requested_salary','35000000');
    const createdApplication=await submit(page,'applications/');
    assert(createdApplication.application.id,'Application response omitted id.');
    await page.waitForFunction(()=>!document.querySelector('#rh-dialog').open);
    await waitReady(page);

    // Search for the saved record, open its real detail, and verify that it is persisted.
    await page.locator('[data-tab="applications"]').click();
    await waitReady(page);
    await page.locator('#rh-search').fill('متقاضی آزمایشی مرورگر');
    await page.getByText('متقاضی آزمایشی مرورگر',{exact:true}).first().waitFor();
    await page.getByText('متقاضی آزمایشی مرورگر',{exact:true}).first().click();
    await page.locator('#rh-dialog[open]').waitFor();
    await page.locator('#rh-dialog-body').getByText('متقاضی آزمایشی مرورگر',{exact:true}).first().waitFor();
    await assertNoOverflow(page,'desktop detail');
    await page.screenshot({path:path.join(output,'02-desktop-applicant.png'),fullPage:true});

    const applicationEndpoint=`applications/${createdApplication.application.id}/`;
    await page.locator('[data-detail-tab="evaluation"]').click();
    for(const input of await page.locator('#rh-dialog [data-score]').all()) await input.fill('84');
    await fill(page,'evidence','نتیجه آزمون مرورگر: تکلیف مرتبط کامل شد.');
    await select(page,'recommendation','advance');
    const evaluation=await submit(page,applicationEndpoint,200,'evaluate');
    assert.equal(evaluation.application.evaluations.length,1,'Independent evaluation did not persist.');
    assert.equal(Number(evaluation.application.evaluations[0].total),84,'Evaluation weighting changed scores.');
    await page.locator('#rh-dialog .rh-evaluation').waitFor();

    await page.locator('[data-detail-tab="history"]').click();
    await fill(page,'text','یادداشت آزمایشی مرورگر برای پیگیری تماس');
    const note=await submit(page,applicationEndpoint,200,'note');
    assert(note.application.activities.some(activity=>activity.text.includes('یادداشت آزمایشی مرورگر')),
      'Saved note is missing from audit history.');
    await page.locator('.rh-timeline').getByText('یادداشت آزمایشی مرورگر برای پیگیری تماس',{exact:true}).waitFor();

    await page.locator('[data-detail-tab="followup"]').click();
    await select(page,'stage','rejected');
    await fill(page,'decision_reason','');
    await submit(page,applicationEndpoint,400,'update');
    assert.equal(await page.locator('#rh-dialog [name="stage"]').inputValue(),'rejected',
      'Rejected decision validation lost form state.');
    await select(page,'stage','screening');
    await fill(page,'next_action','پیگیری ثبت‌شده در آزمون مرورگر');
    const followup=await submit(page,applicationEndpoint,200,'update');
    assert.equal(followup.application.stage,'screening');
    await page.waitForFunction(()=>document.querySelector('#rh-dialog [name="next_action"]')?.value==='پیگیری ثبت‌شده در آزمون مرورگر');
    await closeDialog(page);
    await page.locator('#rh-search').fill('');

    await page.locator('.rh-actions [data-action="create-ad"]').click();
    await select(page,'job',createdJob.job.id);
    await fill(page,'title','آگهی ثبت‌شده در آزمون مرورگر');
    await fill(page,'body','متن ساختگی؛ هیچ انتشار خارجی انجام نمی‌شود.');
    await select(page,'status','active');
    await submit(page,'ads/',400,'ad');
    assert.equal(await page.locator('#rh-dialog [name="title"]').inputValue(),'آگهی ثبت‌شده در آزمون مرورگر');
    await select(page,'status','draft');
    await submit(page,'ads/',200,'ad');
    await page.waitForFunction(()=>!document.querySelector('#rh-dialog').open);
    await waitReady(page);

    for(const [label,width,height] of [['tablet',820,1180],['mobile',390,844]]) {
      await page.setViewportSize({width,height});
      await page.locator('[data-tab="jobs"]').click();
      await waitReady(page);
      await assertNoOverflow(page,`${label} positions`);
      await page.screenshot({path:path.join(output,`03-${label}-positions.png`),fullPage:true});
      await page.locator('[data-tab="applications"]').click();
      await waitReady(page);
      await assertNoOverflow(page,`${label} applicants`);
      await page.getByText('متقاضی آزمایشی 1',{exact:true}).first().click();
      await page.locator('#rh-dialog[open]').waitFor();
      await page.locator('#rh-dialog .rh-detail-person h3').filter({hasText:'متقاضی آزمایشی 1'}).waitFor();
      await assertNoOverflow(page,`${label} detail`);
      await page.screenshot({path:path.join(output,`04-${label}-applicant.png`),fullPage:true});
      await closeDialog(page);
    }
    assert.equal(await page.evaluate(()=>window.__recruitmentQaDocument),'same-document',
      'Recruitment workflow unexpectedly reloaded the page.');
    await assertFoldExecutiveNavigation(browser);
    // Actual employee home -> submit idea -> owner review -> employee status.
    const employeeIdeaContext = await browser.newContext({viewport:{width:390,height:844},hasTouch:true,isMobile:true,locale:'fa-IR',userAgent:'Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/126.0 Mobile Safari/537.36'});
    await employeeIdeaContext.addCookies([fixture.employee_cookie]);
    const employeeIdeaPage = await employeeIdeaContext.newPage();
    await employeeIdeaPage.goto(origin + '/');
    assert.equal(await employeeIdeaPage.locator('.gl-quick-actions a[href="/creative-ideas/"]').count(),0);
    await employeeIdeaPage.locator('[data-staff-mobile-more]').click();
    await employeeIdeaPage.locator('#staffMobileMore a[href="/creative-ideas/"]').click();
    await employeeIdeaPage.locator('.idea-space h1').waitFor();
    assert.equal(await employeeIdeaPage.locator('.idea-space h1').innerText(),'ایده من');
    assert.equal(await employeeIdeaPage.locator('.idea-space form input:not([type=hidden]), .idea-space form textarea, .idea-space form select').count(),2);
    await employeeIdeaPage.locator('#id_category').selectOption('wellbeing');
    await employeeIdeaPage.locator('#id_description').fill('Synthetic idea browser fixture');
    await employeeIdeaPage.locator('.idea-space form button[type=submit]').click();
    await employeeIdeaPage.locator('.idea-card').filter({hasText:'Synthetic idea browser fixture'}).waitFor();
    await assertNoOverflow(employeeIdeaPage,'employee ideas mobile');
    await employeeIdeaPage.screenshot({path:path.join(output,'ideas-employee-mobile.png'),fullPage:true});
    const ownerIdeaContext=await browser.newContext({viewport:{width:1440,height:1000},locale:'fa-IR'});
    await ownerIdeaContext.addCookies([fixture.cookie]);
    const ownerIdeaPage=await ownerIdeaContext.newPage();
    await ownerIdeaPage.goto(origin+'/management/creative-ideas/');
    const ideaCard=ownerIdeaPage.locator('.idea-card').filter({hasText:'Synthetic idea browser fixture'});
    await ideaCard.waitFor();
    await ideaCard.locator('summary').click();
    await ideaCard.locator('select[name=status]').selectOption('review');
    await ideaCard.locator('button').click();
    await ideaCard.locator('summary').click();
    await ideaCard.locator('.idea-status').filter({hasText:'در حال بررسی'}).waitFor();
    await assertNoOverflow(ownerIdeaPage,'management ideas desktop');
    await ownerIdeaPage.screenshot({path:path.join(output,'ideas-management-desktop.png'),fullPage:true});
    await employeeIdeaPage.reload();
    await employeeIdeaPage.locator('.idea-card').filter({hasText:'Synthetic idea browser fixture'}).locator('.idea-status').filter({hasText:'در حال بررسی'}).waitFor();
    await ownerIdeaContext.close();
    await employeeIdeaContext.close();
    // The specialized desks may hide the shared sidebar or More menu.
    for (const [role,cookie] of Object.entries(fixture.role_cookies||{})) {
      const ctx=await browser.newContext({viewport:{width:390,height:844},hasTouch:true,isMobile:true,locale:'fa-IR',userAgent:'Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/126.0 Mobile Safari/537.36'});
      try {
        await ctx.addCookies([cookie]);
        const p=await ctx.newPage();
        await p.goto(origin+'/');
        await p.locator('.gl-idea-quick').waitFor({state:'visible',timeout:10000});
        assert.equal(await p.locator('.gl-quick-actions a[href="/creative-ideas/"]').count(),0,role+' primary buttons changed');
        await p.screenshot({path:path.join(output,'ideas-home-'+role+'.png')});
        if(role==='referral_supervisor') await assertNoOverflow(p,role+' idea entry home');
        const nav=p.locator('.staff-mobile-nav');
        await nav.waitFor({state:'visible'});
        assert.equal(await p.locator('.app-sidebar').isVisible(),false,role+' old sidebar must not compete on phones');
        const items=await nav.locator('a,button').evaluateAll(els=>els.map(e=>({x:e.getBoundingClientRect().x,right:e.getBoundingClientRect().right,width:e.getBoundingClientRect().width,height:e.getBoundingClientRect().height,text:e.innerText})));
        assert.equal(items.length,role==='referral_supervisor'?3:5,role+' stable main slots');
        for(const item of items){assert.ok(item.x>=0&&item.right<=390&&item.width>=44&&item.height>=44,role+' tap target '+JSON.stringify(item));}
        if(role==='consultant')assert.equal(await nav.locator('a[href="/finance/entry/"]').count(),1);
        await nav.locator('[data-staff-mobile-more]').click();
        await p.locator('#staffMobileMore[open]').waitFor();
        assert.equal(await p.locator('#staffMobileMore a[href="/creative-ideas/"]').count(),1);
        if(role==='call_center'){assert.equal(await p.locator('#staffMobileMore a[href="/call-center/"]').count(),1);assert.equal(await p.locator('#staffMobileMore a[href="/appointments/"]').count(),1);}
        if(role==='consultant')assert.ok(await p.locator('#staffMobileMore a[href="/reports/"]').count());
        await p.screenshot({path:path.join(output,'staff-more-'+role+'.png')});
        await p.locator('[data-staff-mobile-close]').click();
        await p.locator('#staffMobileMore[open]').waitFor({state:'detached'});
        await p.screenshot({path:path.join(output,'staff-mobile-'+role+'.png')});
        if(role==='consultant'){
          for(const width of [360,412]){
            await p.setViewportSize({width,height:800});
            const boxes=await nav.locator('a,button').evaluateAll(els=>els.map(e=>e.getBoundingClientRect().toJSON()));
            assert.ok(boxes.every(b=>b.x>=0&&b.right<=width&&b.width>=44&&b.height>=44),'consultant '+width+'px mobile fit');
          }
          for(const viewport of [{width:820,height:1180},{width:1440,height:1000}]){
            await p.setViewportSize(viewport);
            assert.equal(await nav.isVisible(),false,'tablet/desktop keep old nav');
            assert.equal(await p.locator('.app-sidebar').isVisible(),true,'consultant original sidebar preserved');
          }
          await p.setViewportSize({width:390,height:844});
        }

        await p.locator('.gl-idea-quick').click();
        await p.locator('.idea-space h1').waitFor();
        assert.equal(await p.locator('.idea-space h1').innerText(),'ایده من');
        await p.screenshot({path:path.join(output,'ideas-entry-'+role+'.png'),fullPage:true});
      }finally{await ctx.close()}
    }


    assert.deepEqual(errors,[],'Uncaught frontend errors');
    assert.deepEqual(failures,[],'Server failed during browser workflow');
    fs.writeFileSync(path.join(output,'result.json'),JSON.stringify({
      ok:true,viewports:['1440x1000','820x1180','390x844'],
      checks:['evergreen-public-multi-role','evergreen-private-scoped-bank','evergreen-six-responsive-sizes','management-menu','six-tabs','same-document','dialog-focus','server-validation-preserves-input',
        'create-job','create-application','persisted-applicant-detail','evaluation','audit-note',
        'required-rejection-reason','followup','ad-registration','responsive-overflow','no-js-errors'],
    },null,2));
    console.log('Recruitment browser workflow passed at desktop, tablet, and mobile sizes.');
  } catch(error) {
    if(page) await page.screenshot({path:path.join(output,'failure.png'),fullPage:true}).catch(()=>{});
    fs.writeFileSync(path.join(output,'failure.json'),JSON.stringify({message:error.message,stack:error.stack,errors,failures},null,2));
    throw error;
  } finally {
    await browser.close();
  }
})().catch(error=>{console.error(error);process.exitCode=1;});

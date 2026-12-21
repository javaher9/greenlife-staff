window.greenLifeOffice = function(root, redraw, refreshRoom) {
  const get = s => root.querySelector(s), all = s => root.querySelectorAll(s);
  const panel = get('#ao-sales'), next = get('.ao-actions'), list = get('.ao-rows');
  const pulse = get('.ao-pulse'), pager = get('.ao-pages'), report = get('.ao-report');
  const acquisition = get('.ao-acquisition'), intake = get('.ao-acq-report');
  const n = value => Number(value).toLocaleString('en-US', {maximumFractionDigits:3});
  const time = value => new Date(value).toLocaleTimeString('en-GB',{timeZone:'Asia/Tehran',hour:'2-digit',minute:'2-digit'});
  const labels = {unassigned:'تعیین مسئول',first:'تماس اول',due:'پیگیری موعددار',retry:'تلاش دوباره'};
  let desk = 'auto', page = 1, days = 7, channel = '', pending = '', filterName = '', paused = false;
  let jobs, stats, current, recovery = '';
  let intakeRequest, intakeDays = 30, acquired = '';
  function add(parent, tag, value, cls) {
    const el = document.createElement(tag);
    if (value != null) el.textContent = value;
    if (cls) el.className = cls;
    parent.append(el);
    return el;
  }
  function age(minutes) {
    if (minutes == null) return '';
    if (minutes < 60) return n(minutes)+' دقیقه';
    if (minutes < 1440) return n(Math.floor(minutes/60))+' ساعت و '+n(minutes%60)+' دقیقه';
    return n(Math.floor(minutes/1440))+' روز و '+n(Math.floor((minutes%1440)/60))+' ساعت';
  }
  async function read(params, request) {
    const timer = setTimeout(()=>request.abort(),15000);
    try {
      const r = await fetch(panel.dataset.url+'?'+new URLSearchParams(params),{cache:'no-store',signal:request.signal});
      if (!r.ok) throw Error();
      return await r.json();
    } finally {clearTimeout(timer)}
  }
  function paintDesks(data) {
    all('.gl-office [data-desk],.ao-desks [data-desk]').forEach(el=>{
      const key = el.dataset.desk, count = data?.counts[key], active = data?.selected===key;
      el.setAttribute('aria-pressed',String(active));
      el.setAttribute('aria-label',labels[key]+(count==null?'': '، '+n(count)));
      el.classList.toggle('selected',active);
      el.classList.toggle('busy',!!(data?.healthy && count && !paused));
      el.querySelector('b,[data-count]').textContent = count==null?'—':n(count);
    });
    pulse.classList.toggle('fresh',!!data?.healthy);
    pulse.textContent = !data?'وضعیت نامشخص':!data.scan?'هنوز پایش ثبت نشده':
      (data.healthy?'آخرین پایش خودکار · ':'پایش عقب افتاده · ')+time(data.scan);
    pulse.title = data?.scan ? new Date(data.scan).toLocaleString('fa-IR',{timeZone:'Asia/Tehran'}) : '';
  }
  function queue(data) {
    current=data;
    page=data.page;
    paintDesks(data);
    const key=data.selected;
    next.dataset.desk=key;
    const mixed=key==='auto';
    const total=mixed?Object.values(data.counts).reduce((sum,c)=>sum+c,0):data.counts[key];
    get('.ao-title').textContent=(mixed?'صف پیشنهادی':labels[key])+' · '+n(total);
    get('.ao-asof').textContent='صف فعلی · '+data.stamp;
    get('.ao-scope').textContent=({IR:'ایران',TR:'ترکیه',ALL:'همهٔ کشورها'})[data.scope]||data.scope;
    get('.ao-auto').setAttribute('aria-pressed',String(desk==='auto'));
    get('.ao-rule').textContent=recovery?filterName+' · فقط موارد مجاز و بدون موعد، از قدیمی‌ترین تخصیص در کل سوابق':({
      auto:'نوبتی از هر میز، با اولویت لیدهای واگذارشده در ۲ ساعت اخیر و تماس‌های امروز که وقتشان رسیده',
      unassigned:data.routingOpen?'ورودی‌های بدون مسئول در ۷ روز اخیر':'در این ساعت توزیع خودکار بسته است.',
      first:'از زمان تخصیص در ۷ روز اخیر، به ترتیب بیشترین انتظار',
      due:'موعد رسیده یا گذشته، به ترتیب زمان وعده',
      retry:'تماس بی‌پاسخ از ۲۴ ساعت تا ۷ روز پیش، بدون موعد بعدی'
    })[key];
    if(recovery) get('.ao-rule').textContent+=' · پرونده در برگه جدید باز می‌شود';
    const fragment=document.createDocumentFragment();
    for(const row of data.rows) {
      const a=add(fragment,'a',null,'ao-lead');
      const task=row.desk||key;
      a.dataset.desk=task;
      a.href=row.url;
      if(recovery){a.target='_blank';a.rel='noopener'}
      const copy=add(a,'div'), title=add(copy,'strong',row.name);
      add(title,'span',row.flower);
      const delay=age(row.ageMinutes);
      const detail=task==='due'? row.reason+(delay?' · '+delay+' گذشته':''):
          task==='retry'? delay+' از آخرین تلاش':delay+' انتظار';
      const line=add(copy,'small');
      if(mixed)add(line,'b',task==='due'?'پیگیری':labels[task]);
      line.append(detail);
      add(a,'em',task==='unassigned'?'تخصیص ←':'پرونده ←');
    }
    if(!data.rows.length) add(fragment,'p',acquired?'فعلاً مورد قابل پیگیری در این صف نیست. لیدهای در انتظار تخصیص در ساعت توزیع وارد صف می‌شوند.':pending?'در این صف، لیدی بدون تماس ثبت‌شده که اکنون قابل پیگیری باشد پیدا نشد.':channel?'برای این کانال در این صف موردی نیست.':
      'در این صف موردی برای اقدام نیست.','ao-empty');
    const oldFocus=root.activeElement;
    const preserve=oldFocus?.matches('.ao-lead')?oldFocus.href:null;
    list.replaceChildren(fragment);
    if(preserve) [...list.children].find(a=>a.href===preserve)?.focus({preventScroll:true});
    pager.hidden=data.pages<=1;
    pager.style.display=pager.hidden?'none':'';
    pager.querySelector('span').textContent=n(page)+' از '+n(data.pages);
    get('[data-page="-1"]').disabled=page<=1;
    get('[data-page="1"]').disabled=page>=data.pages;
  }
  async function refreshQueue(scroll=false) {
    jobs?.abort();
    const req=jobs=new AbortController();
    next.setAttribute('aria-busy','true');
    const reset=get('.ao-reset');
    reset.hidden=!filterName;
    const period=acquired?intakeDays:days;
    reset.textContent=recovery?filterName+' ×':filterName+' · '+(period===1?'امروز':n(period)+' روز')+' ×';
    reset.setAttribute('aria-label','حذف فیلتر '+filterName);
    try {
      const params={desk,page,days:period};
      if(recovery){params.recover=recovery;delete params.days}
      else if(acquired)params.acquired=acquired;
      else if(pending)params.pending=pending;
      else if(channel)params.channel=channel;
      const data=await read(params,req);
      if(req!==jobs)return;
      queue(data);
    } catch {
      if(req!==jobs)return;
      current=null;
      paintDesks(null);
      list.textContent='صف دریافت نشد. دوباره به‌روزرسانی کنید.';
      get('.ao-title').textContent='اولویت پیگیری';
      get('.ao-asof').textContent=get('.ao-rule').textContent='';
      pager.hidden=true;
    } finally {
      if(req===jobs)next.removeAttribute('aria-busy');
    }
    if(scroll && root.host.clientWidth<=870) next.scrollIntoView({block:'nearest'});
  }
  function select(key) {
    if(recovery){recovery='';filterName=''}
    desk=key; page=1;
    refreshQueue(true);
  }
  function filterQueue(row=null, originalDesk='', agent=null, flower=null) {
    recovery=flower?.id||'';
    acquired=agent?.key||'';
    channel=row?.key||'';
    pending=originalDesk;
    filterName=acquired?'جذب · '+agent.label:pending?'بدون تماس ثبت‌شده · میز '+labels[pending]:(row?.label||'');
    if(recovery)filterName='تماس اول · '+flower.name;
    desk=recovery?'first':'auto';page=1;
    list.textContent='در حال بررسی لیدها…';
    pager.hidden=true;
    refreshQueue();
    next.focus({preventScroll:true});
    (recovery?next:root.host.clientWidth<=870?get('.ao-bottom'):get('.ao-columns')).scrollIntoView({block:'start'});
  }
  all('.gl-office [data-desk],.ao-desks [data-desk]').forEach(el=>{
    el.addEventListener('click',()=>select(el.dataset.desk));
    if(el.tagName==='g') el.addEventListener('keydown',e=>{
      if(e.key===' '||e.key==='Enter'){e.preventDefault();select(el.dataset.desk)}
    });
  });
  get('.ao-auto').onclick=()=>select('auto');
  get('.ao-reset').onclick=()=>filterQueue();
  all('[data-page]').forEach(b=>b.onclick=()=>{page+=Number(b.dataset.page);refreshQueue()});
  get('.ao-motion').onclick=event=>{
    paused=!paused;
    event.currentTarget.textContent=paused?'ادامهٔ حرکت':'توقف حرکت';
    event.currentTarget.setAttribute('aria-pressed',String(paused));
    paintDesks(current);
  };
  function deskResults(frag,data) {
    add(frag,'h3','نتیجه به تفکیک میز اولیه');
    add(frag,'p','هر لید به اولین میزی که آن را شناسایی کرده نسبت داده می‌شود. تماس بی‌پاسخ هم یک تلاش است. دکمهٔ هر میز، لیدهای قابل پیگیری را که از آن زمان هیچ تماسی برایشان ثبت نشده نشان می‌دهد.');
    const grid=add(frag,'div',null,'ao-breakdown');
    for(const r of data.desks) {
      const card=add(grid,'article');
      card.dataset.desk=r.key;
      const header=add(card,'div',null,'ao-line');
      add(header,'h4',labels[r.key]);
      add(header,'small',n(r.total)+' لید');
      const rate=r.total?Math.round(r.contacted*1000/r.total)/10:null;
      const bar=add(card,'div',null,'ao-progress');
      add(bar,'i').style.width=(rate||0)+'%';
      const metrics=add(card,'dl');
      function metric(label,value) {
        add(metrics,'dt',label);
        add(metrics,'dd',value);
      }
      metric('ثبت تماس',rate==null?'—':n(r.contacted)+' نفر · '+n(rate)+'٪');
      metric('نوبت',n(r.booked));
      if(data.finance) {
        metric('با بیعانه',n(r.paid));
        metric('میلیون تومان',n(r.millions));
      }
      const open=add(card,'button','صف بدون تماس ثبت‌شده ←');
      open.type='button';
      open.setAttribute('aria-label','صف بدون تماس ثبت‌شده از میز '+labels[r.key]);
      open.disabled=r.total===r.contacted;
      open.onclick=()=>filterQueue(null,r.key);
    }
  }
  function outcome(data) {
    const d=data.detected, frag=document.createDocumentFragment();
    const totals=add(frag,'div',null,'ao-stats');
    const cards=[['لید شناسایی‌شده',d.total],['با تماس ثبت‌شده',d.contacted],['دارای نوبت',d.booked]];
    if(data.finance) cards.push(['دارای بیعانهٔ تأییدشده',d.paid],['بیعانه · میلیون تومان',d.millions]);
    for(const [label,value] of cards){
      const stat=add(totals,'div',null,'ao-stat');
      add(stat,'small',label);add(stat,'b',n(value));
    }
    add(frag,'p','این اعداد مربوط به لیدهایی است که در این بازه شناسایی شدند. فقط نتایج پس از شناسایی محاسبه می‌شود. نوبت لغوشده یا عدم مراجعه حذف می‌شود.');
    deskResults(frag,data);
    add(frag,'h3','عملکرد کانال‌های جذب');
    add(frag,'p','برای دیدن صف‌های هر کانال، نام آن را انتخاب کنید. هر ورودی این بازه یک بار شمرده می‌شود.');
    const wrap=add(frag,'div',null,'ao-table'), table=add(wrap,'table');
    const head=add(add(table,'thead'),'tr'), body=add(table,'tbody');
    const fields=['کانال','ورودی','ثبت پیگیری','سابقهٔ نوبت','نرخ نوبت'];
    if(data.finance) fields.push('بیعانه‌دار','میلیون تومان');
    fields.forEach(label=>add(head,'th',label));
    function row(parent,r){
      const tr=add(parent,'tr'), name=add(tr,'td');
      if(r.key){
        const b=add(name,'button',r.label+' ↖');
        b.type='button';b.onclick=()=>filterQueue(r);
      } else name.textContent='جمع ورودی‌ها';
      [r.total,r.contacted,r.booked].forEach(value=>add(tr,'td',n(value)));
      const rate=r.total?Math.round(r.booked*1000/r.total)/10:0;
      const cell=add(tr,'td',r.total?n(rate)+'٪':'—');
      if(r.total)add(cell,'i').style.setProperty('--pct',rate+'%');
      if(data.finance){add(tr,'td',n(r.paid));add(tr,'td',n(r.millions))}
    }
    data.channels.forEach(r=>row(body,r));
    row(add(table,'tfoot'),data.incoming);
    add(frag,'p','پیگیری شامل تلاش بی‌پاسخ هم هست. سابقهٔ نوبت شامل لغوشده‌هاست.'+
      (data.finance?' مبالغ فقط بیعانه‌های تأییدشدهٔ متصل به همین لیدها هستند.':''));
    report.replaceChildren(frag);
  }
  async function results(){
    stats?.abort();
    const req=stats=new AbortController();
    try{
      const data=await read({view:'results',days},req);
      if(req===stats)outcome(data);
    }catch{
      if(req===stats)report.textContent='دریافت گزارش انجام نشد. دوباره به‌روزرسانی کنید.';
    }
  }
  all('.ao-period button').forEach(btn=>btn.onclick=()=>{
    days=Number(btn.dataset.days);
    all('.ao-period button').forEach(b=>b.setAttribute('aria-pressed',String(btn===b)));
    report.textContent='در حال محاسبه…';
    results();
    if(channel||pending){page=1;refreshQueue()}
  });
  function metric(parent,label,value,cls) {
    const item=add(parent,'span',null,cls);
    add(item,'small',label);
    add(item,'b',n(value)).dir='ltr';
    return item;
  }
  function delivery(parent,r,finance) {
    if(!r.flowers.length) {
      add(parent,'p',r.pending?'این لیدها هنوز به گل‌ها واگذار نشده‌اند.':'در این بازه لید جدیدی به گل‌ها تحویل نشده است.');
      return;
    }
    add(parent,'h4','لیدها به تفکیک گل فعلی');
    for(const f of r.flowers) {
      const row=add(parent,'div',null,'ao-acq-flower');
      add(row,'strong',f.name);
      metric(row,'تحویل',f.fresh);
      metric(row,'ثبت تماس',f.contacted);
      metric(row,'نوبت',f.booked);
      if(finance) {
        metric(row,'خریدار',f.sold);
        metric(row,'فروش',f.salesMillions,'ao-acq-money');
        metric(row,'دریافت',f.receivedMillions);
        metric(row,'از آن بیعانه',f.depositMillions);
      }
    }
  }
  function showIntake(data) {
    const t=data.totals, finance=data.finance, frag=document.createDocumentFragment();
    const totals=add(frag,'div',null,'ao-acq-totals');
    metric(totals,'لید جدید',t.fresh);
    metric(totals,'تحویل به گل‌ها',t.delivered);
    metric(totals,'منتظر تخصیص',t.pending,t.pending?'ao-acq-wait':'');
    metric(totals,'دارای نوبت',t.booked);
    if(finance) {
      metric(totals,'فروش تسویه‌شده',t.salesMillions,'ao-acq-money');
      metric(totals,'دریافتی تأییدشده',t.receivedMillions);
    }
    add(frag,'p','فقط شماره‌هایی که در این بازه برای اولین بار به‌عنوان لید ثبت شدند. '+n(t.returning)+' درخواست از شماره‌های قبلی جدا شد.');
    const title=add(frag,'div',null,'ao-line');
    add(title,'h3',finance?'فروش هر ایجنت':'عملکرد هر ایجنت');
    if(finance)add(title,'small','مبالغ به میلیون تومان');
    const expanded=new Set([...intake.querySelectorAll('[aria-expanded="true"]')].map(btn=>btn.dataset.agent));
    const focused=intake.contains(root.activeElement)?root.activeElement:null;
    let refocus;
    data.agents.forEach((r,index)=>{
      const card=add(frag,'article',null,'ao-acq-agent');
      const toggle=add(card,'button',null,'ao-acq-toggle');
      toggle.type='button';
      toggle.dataset.agent=r.key;
      const heading=add(toggle,'span',null,'ao-acq-label');
      add(heading,'strong',r.label);
      add(heading,'small',r.description);
      const counts=add(toggle,'span',null,'ao-acq-counts');
      metric(counts,'جدید',r.fresh);
      metric(counts,'تحویل',r.delivered);
      metric(counts,'در انتظار',r.pending,r.pending?'ao-acq-wait':'');
      metric(counts,'ثبت تماس',r.contacted);
      metric(counts,'نوبت',r.booked);
      if(finance) {
        metric(counts,'خریدار',r.sold);
        metric(counts,'فروش',r.salesMillions,'ao-acq-money');
        metric(counts,'دریافتی',r.receivedMillions);
      }
      const hint=add(toggle,'span',null,'ao-acq-hint');
      const detail=add(card,'div',null,'ao-acq-detail');
      detail.id='ao-acq-detail-'+index;
      toggle.setAttribute('aria-controls',detail.id);
      function reveal(open) {
        detail.hidden=!open;
        hint.textContent=open?'بستن −':'گل‌ها و جزئیات ＋';
        toggle.setAttribute('aria-expanded',String(open));
      }
      reveal(expanded.has(r.key));
      toggle.onclick=()=>reveal(detail.hidden);
      const actions=add(detail,'div',null,'ao-line');
      const note=n(r.returning)+' درخواست مجدد'+(finance?' · از دریافتی‌ها '+n(r.depositMillions)+' میلیون تومان بیعانه است.':'');
      add(actions,'small',note);
      const links=add(actions,'div',null,'ao-line');
      const queue=add(links,'button','صف قابل پیگیری ←','ao-acq-queue');
      queue.type='button';
      queue.disabled=!r.fresh;
      queue.onclick=()=>filterQueue(null,'',r);
      queue.setAttribute('aria-label','صف قابل پیگیری '+r.label);
      if(r.url) {
        const url=new URL(r.url,location.origin);
        if(['https:','http:'].includes(url.protocol)) {
          const form=add(links,'a','فرم درخواست تماس ↖');
          form.href=url.href;
          form.target='_blank';
          form.rel='noopener noreferrer';
          form.setAttribute('aria-label','فرم درخواست تماس '+r.label);
        }
      }
      delivery(detail,r,finance);
      if(focused?.closest('article')?.querySelector('.ao-acq-toggle').dataset.agent===r.key)
        refocus=focused.matches('a')?links.querySelector('a'):focused.matches('.ao-acq-queue')?queue:toggle;
    });
    add(frag,'p','تماس بی‌پاسخ هم ثبت تماس است. نوبت‌های لغوشده یا بدون مراجعه حذف شده‌اند.'+
      (finance?' دریافتی شامل بیعانه است و با فروش جمع نمی‌شود.':''));
    intake.replaceChildren(frag);
    if(refocus)refocus.focus({preventScroll:true});
    get('.ao-acq-stamp').textContent=data.stamp?'· '+data.stamp:'';
  }
  async function loadIntake() {
    intakeRequest?.abort();
    const req=intakeRequest=new AbortController();
    intake.setAttribute('aria-busy','true');
    try {
      const data=await read({view:'acquisition',days:intakeDays},req);
      if(req===intakeRequest)showIntake(data);
    }catch{
      if(req!==intakeRequest)return;
      get('.ao-acq-stamp').textContent='';
      intake.textContent='گزارش جذب دریافت نشد. ';
      const retry=add(intake,'button','تلاش دوباره');
      retry.type='button';
      retry.onclick=loadIntake;
    }finally{
      if(req===intakeRequest)intake.removeAttribute('aria-busy');
    }
  }
  all('[data-acq-days]').forEach(btn=>btn.onclick=()=>{
    intakeDays=Number(btn.dataset.acqDays);
    all('[data-acq-days]').forEach(b=>b.setAttribute('aria-pressed',String(btn===b)));
    intake.textContent='در حال بررسی درخواست‌ها…';
    get('.ao-acq-stamp').textContent='';
    loadIntake();
    if(acquired){page=1;refreshQueue()}
  });
  const maker=get('.ao-maker'), created=get('.ao-created'), campaign=get('.ao-campaign');
  let built=0;
  maker.oninput=()=>{built++;created.replaceChildren()};
  maker.onsubmit=async e=>{
    e.preventDefault();
    const turn=++built;
    const url=campaign.dataset.url+'?'+new URLSearchParams({code:maker.querySelector('input').value});
    created.textContent='در حال ساخت…';
    try{
      const r=await fetch(url,{cache:'no-store'});
      if(!r.ok)throw Error();
      const data=await r.json();
      if(turn!==built)return;
      created.replaceChildren();
      const img=add(created,'img');
      img.alt='QR فرم درخواست تماس';
      img.src=url+'&format=png';
      const output=add(created,'div'), input=add(output,'input');
      input.readOnly=true;input.dir='ltr';input.value=data.link;
      input.setAttribute('aria-label','لینک فرم کمپین');
      const copy=add(output,'button','کپی لینک');
      copy.type='button';
      copy.onclick=async()=>{
        try{await navigator.clipboard.writeText(data.link);copy.textContent='کپی شد'}
        catch{input.select();copy.textContent='لینک انتخاب شد'}
      };
      const download=add(output,'a','دریافت QR');
      download.href=img.src;download.download='GreenLife-'+data.code+'.png';
      const open=add(output,'a','دیدن فرم ↖');
      open.href=data.link;open.target='_blank';open.rel='noopener noreferrer';
    }catch{if(turn===built)created.textContent='لینک ساخته نشد. کد کمپین را بررسی کنید.'}
  };
  function flowers(items) {
    const box=get('.ao-flowers');
    box.replaceChildren();
    for(const f of [...items].sort((a,b)=>b.firstWait.count-a.firstWait.count)){
      const a=add(box,'a',null,f.online?'present':'');
      a.href=f.url;
      const id=new URL(f.url,location.href).searchParams.get('flower');
      if(id && f.firstWait.count){
        a.onclick=e=>{
          if(e.ctrlKey||e.metaKey||e.shiftKey||e.altKey)return;
          e.preventDefault();
          filterQueue(null,'',null,{id,name:f.name});
        };
        a.title='بررسی تماس‌های مجاز در کل سوابق';
      }
      add(a,'b',f.name);
      add(a,'span',n(f.firstWait.count)+' در انتظار');
      add(a,'small',f.firstWait.count?'قدیمی‌ترین · '+age(f.firstWait.oldestMinutes):'بدون انتظار');
      if(id && f.firstWait.count)add(a,'small','بررسی صف تماس ←');
    }
    if(!items.length)add(box,'small','اطلاعاتی در دسترس نیست.');
  }
  function show(view) {
    all('[data-panel]').forEach(el=>el.hidden=el.dataset.panel!==view);
    all('.ao-nav button[data-view]').forEach(b=>b.setAttribute('aria-pressed',String(view===b.dataset.view)));
    if(view==='office'){refreshQueue();results();loadIntake()}
    else requestAnimationFrame(redraw);
  }
  all('.ao-nav button:not(.clinic-jump)').forEach(b=>b.onclick=()=>{
    if(location.hash==='#clinic-journey'||location.hash==='#acquisition')history.replaceState(null,'',location.pathname+location.search);
    if(b.classList.contains('ao-acq-jump')) {
      if(panel.hidden)show('office');
      acquisition.focus({preventScroll:true});
      acquisition.scrollIntoView({block:'start'});
      return;
    }
    if(b.dataset.view==='office'&&!panel.hidden)panel.scrollIntoView({block:'start'});
    show(b.dataset.view);
  });
  function refresh(){
    refreshRoom();
    if(!panel.hidden){refreshQueue();results();loadIntake()}
  }
  get('.ao-sync').onclick=refresh;
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
  window.addEventListener('pageshow',ev=>{if(ev.persisted)refresh()});
  setInterval(()=>{if(!document.hidden&&!panel.hidden)refreshQueue()},60000);
  setInterval(()=>{if(!document.hidden&&!panel.hidden){results();loadIntake()}},180000);
  const ready=Promise.all([refreshQueue(),results(),loadIntake()]);
  if(location.hash==='#acquisition') {
    // Both the animated room and the queue above this anchor change height.
    const loaded=document.readyState==='complete'?null:new Promise(resolve=>window.addEventListener('load',resolve,{once:true}));
    Promise.all([ready,loaded,document.fonts.ready]).then(()=>requestAnimationFrame(()=>{
      if(location.hash==='#acquisition'&&!panel.hidden)acquisition.scrollIntoView({block:'start'});
    }));
  }
  return {show,flowers};
};

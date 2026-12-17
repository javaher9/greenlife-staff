window.greenLifeOffice = function(root, redraw, refreshRoom) {
  const get = s => root.querySelector(s), all = s => root.querySelectorAll(s);
  const panel = get('#ao-sales'), next = get('.ao-actions'), list = get('.ao-rows');
  const pulse = get('.ao-pulse'), pager = get('.ao-pages'), report = get('.ao-report');
  const n = value => Number(value).toLocaleString('en-US', {maximumFractionDigits:3});
  const time = value => new Date(value).toLocaleTimeString('en-GB',{timeZone:'Asia/Tehran',hour:'2-digit',minute:'2-digit'});
  const labels = {unassigned:'تعیین مسئول',first:'تماس اول',due:'پیگیری موعددار',retry:'تلاش دوباره'};
  let desk = 'auto', page = 1, days = 7, channel = '', channelName = '', paused = false;
  let jobs, stats, current;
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
    get('.ao-title').textContent=labels[key]+' · '+n(data.counts[key]);
    get('.ao-asof').textContent='صف فعلی · '+data.stamp;
    get('.ao-scope').textContent=({IR:'ایران',TR:'ترکیه',ALL:'همهٔ کشورها'})[data.scope]||data.scope;
    get('.ao-auto').setAttribute('aria-pressed',String(desk==='auto'));
    get('.ao-rule').textContent=({
      unassigned:data.routingOpen?'ورودی‌های بدون مسئول در ۷ روز اخیر':'در این ساعت توزیع خودکار بسته است.',
      first:'از زمان تخصیص در ۷ روز اخیر، به ترتیب بیشترین انتظار',
      due:'موعد رسیده یا گذشته، به ترتیب زمان وعده',
      retry:'تماس بی‌پاسخ از ۲۴ ساعت تا ۷ روز پیش، بدون موعد بعدی'
    })[key];
    const fragment=document.createDocumentFragment();
    for(const row of data.rows) {
      const a=add(fragment,'a',null,'ao-lead');
      a.href=row.url;
      const copy=add(a,'div'), title=add(copy,'strong',row.name);
      add(title,'span',row.flower);
      const delay=age(row.ageMinutes);
      const detail=key==='due'? row.reason+(delay?' · '+delay+' گذشته':''):
          key==='retry'? delay+' از آخرین تلاش':delay+' انتظار';
      add(copy,'small',detail);
      add(a,'em',key==='unassigned'?'تخصیص ←':'پرونده ←');
    }
    if(!data.rows.length) add(fragment,'p',channel?'برای این کانال در این صف موردی نیست.':
      'در این صف موردی برای اقدام نیست.','ao-empty');
    const oldFocus=root.activeElement;
    const preserve=oldFocus?.matches('.ao-lead')?oldFocus.href:null;
    list.replaceChildren(fragment);
    if(preserve) [...list.children].find(a=>a.href===preserve)?.focus({preventScroll:true});
    pager.hidden=data.pages<=1;
    pager.querySelector('span').textContent=n(page)+' از '+n(data.pages);
    get('[data-page="-1"]').disabled=page<=1;
    get('[data-page="1"]').disabled=page>=data.pages;
  }
  async function refreshQueue(scroll=false) {
    jobs?.abort();
    const req=jobs=new AbortController();
    next.setAttribute('aria-busy','true');
    const reset=get('.ao-reset');
    reset.hidden=!channel;
    reset.textContent=channelName+' · '+(days===1?'امروز':'۷ روز')+' ×';
    try {
      const data=await read({desk,page,days,channel},req);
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
    desk=key; page=1;
    refreshQueue(true);
  }
  function applyChannel(row) {
    channel=row?.key||'';channelName=row?.label||'';
    desk='auto';page=1;
    refreshQueue();
    get('.ao-columns').scrollIntoView({block:'start'});
  }
  all('.gl-office [data-desk],.ao-desks [data-desk]').forEach(el=>{
    el.addEventListener('click',()=>select(el.dataset.desk));
    if(el.tagName==='g') el.addEventListener('keydown',e=>{
      if(e.key===' '||e.key==='Enter'){e.preventDefault();select(el.dataset.desk)}
    });
  });
  get('.ao-auto').onclick=()=>select('auto');
  get('.ao-reset').onclick=()=>applyChannel(null);
  all('[data-page]').forEach(b=>b.onclick=()=>{page+=Number(b.dataset.page);refreshQueue()});
  get('.ao-motion').onclick=event=>{
    paused=!paused;
    event.currentTarget.textContent=paused?'ادامهٔ حرکت':'توقف حرکت';
    event.currentTarget.setAttribute('aria-pressed',String(paused));
    paintDesks(current);
  };
  function outcome(data) {
    const d=data.detected, frag=document.createDocumentFragment();
    const totals=add(frag,'div',null,'ao-stats');
    const cards=[['لید شناسایی‌شده',d.total],['دارای نوبت بعد از شناسایی',d.booked]];
    if(data.finance) cards.push(['دارای بیعانهٔ تأییدشده',d.paid],['بیعانه · میلیون تومان',d.millions]);
    for(const [label,value] of cards){
      const stat=add(totals,'div',null,'ao-stat');
      add(stat,'small',label);add(stat,'b',n(value));
    }
    add(frag,'p','لیدهایی که پایش خودکار در این بازه برای اولین بار پیدا کرده است. فقط نتایج بعد از شناسایی محاسبه می‌شود. نوبت لغوشده یا عدم مراجعه حذف می‌شود.');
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
        b.type='button';b.onclick=()=>applyChannel(r);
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
    if(channel){page=1;refreshQueue()}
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
      add(a,'b',f.name);
      add(a,'span',n(f.firstWait.count)+' در انتظار');
      add(a,'small',f.firstWait.count?'قدیمی‌ترین · '+age(f.firstWait.oldestMinutes):'بدون انتظار');
    }
    if(!items.length)add(box,'small','اطلاعاتی در دسترس نیست.');
  }
  function show(view) {
    all('[data-panel]').forEach(el=>el.hidden=el.dataset.panel!==view);
    all('.ao-nav button').forEach(b=>b.setAttribute('aria-pressed',String(view===b.dataset.view)));
    if(view==='office'){refreshQueue();results()}
    else requestAnimationFrame(redraw);
  }
  all('.ao-nav button:not(.clinic-jump)').forEach(b=>b.onclick=()=>{
    if(location.hash==='#clinic-journey')history.replaceState(null,'',location.pathname+location.search);
    show(b.dataset.view);
  });
  function refresh(){
    refreshRoom();
    if(!panel.hidden){refreshQueue();results()}
  }
  get('.ao-sync').onclick=refresh;
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
  window.addEventListener('pageshow',ev=>{if(ev.persisted)refresh()});
  setInterval(()=>{if(!document.hidden&&!panel.hidden)refreshQueue()},60000);
  setInterval(()=>{if(!document.hidden&&!panel.hidden)results()},180000);
  refreshQueue();results();
  return {show,flowers};
};
